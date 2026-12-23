"""Layer 4: put the papers and the database facts into one file, then into a vector database.

Every piece of a paper and every database fact becomes one item. All items have the same fields.
The items are saved in layer4_knowledge_base.json.

Then every item is cut into short chunks. The PubMedBERT model turns each chunk into a vector, which is a
list of 768 numbers that stands for its meaning. ChromaDB saves the vectors in the folder vector_db,
so Layer 5 can search by meaning.

Run it alone with: python layer4_build_knowledge_base.py path/to/run_folder
"""
import json
import sys
import time
from datetime import date
from pathlib import Path

import chromadb
import requests
from chromadb.config import Settings
from sentence_transformers import SentenceTransformer

UNIPROT_URL = "https://rest.uniprot.org/uniprotkb/{}.json"
OPENTARGETS_URL = "https://api.platform.opentargets.org/api/v4/graphql"
TRIALS_URL = "https://clinicaltrials.gov/api/v2/studies"
HEADERS = {"User-Agent": "RAG-Dossier-Layer4"}
TRIES = 3
MAX_LISTED = 15    # the longest list we write into one sentence
MAX_TRIALS = 25
TOP_TISSUES = 10

MEANING_MODEL = "NeuML/pubmedbert-base-embeddings"    # trained on medical papers. Layer 5 must use the same model
COLLECTION = "knowledge_base"                         # the name of our collection inside ChromaDB
CHUNK_WORDS = 120    # the model cannot read a very long text, so items are cut into chunks
CHUNK_STEP = 100     # each chunk starts 100 words after the last one, so 20 words overlap
BATCH = 500          # how many chunks are saved at a time

RESULT_FIELDS = ["genes", "relation", "statement", "lost_or_mutated", "study_type", "sentence"]

# Open Targets needs a query that names every field we want back.
ASSOCIATION_QUERY = """query($id: String!, $disease: [String!]) { target(ensemblId: $id) {
  associatedDiseases(Bs: $disease) { count rows { score disease { id name } datatypeScores { id score } } }
} }"""
CORE_QUERY = """query($id: String!) { target(ensemblId: $id) {
  geneticConstraint { constraintType score exp obs oe oeLower oeUpper upperBin6 }
  tractability { label modality value }
  safetyLiabilities { event datasource effects { direction dosing } }
  isEssential
  depMapEssentiality { tissueName screens { geneEffect } }
} }"""
DRUGS_QUERY = """query($id: String!) { target(ensemblId: $id) {
  drugAndClinicalCandidates { count rows { maxClinicalStage drug { id name drugType }
    diseases { diseaseFromSource disease { name } } } }
} }"""
EXPRESSION_QUERY = """query($id: String!) { target(ensemblId: $id) {
  baselineExpression(page: {index: 0, size: 3000}) { count rows {
    unit datasourceId median tissueBiosampleFromSource celltypeBiosampleFromSource
    tissueBiosample { biosampleName } } }
} }"""


def read_json(path):
    if not path.exists():
        raise FileNotFoundError(f"{path.name} is missing from {path.parent}")
    return json.loads(path.read_text(encoding="utf-8"))


def make_item(item_id, kind, section, text, source, title, link, year, paper_section="", data=None):
    return {"id": item_id, "kind": kind, "dossier_section": section, "text": text, "source_name": source,
            "title": title, "year": year, "link": link, "paper_section": paper_section, "results": [],
            "genes": [], "data": data or {}}


def join_list(parts):
    """Join the parts with semicolons. Say how many are left out if the list is long."""
    text = "; ".join(parts[:MAX_LISTED])
    if len(parts) > MAX_LISTED:
        text += f"; and {len(parts) - MAX_LISTED} more"
    return text


def short(value):
    """Show a long decimal with 4 digits after the point, for example 0.1913931917543478 as 0.1914.
    Tiny numbers keep 3 significant digits. The full number stays in the data field of the item."""
    if not isinstance(value, float):
        return value
    if value != 0 and abs(value) < 0.001:
        return float(f"{value:.3g}")
    return round(value, 4)


def note_failure(website, failed):
    print(f"   {website}: NOT WORKING. Some facts are missing.")
    if website not in failed:
        failed.append(website)


def ask(website, failed, url, params=None, body=None):
    """Send a request and return the answer. Return None if the website fails 3 times."""
    for attempt in range(1, TRIES + 1):
        try:
            if body:
                reply = requests.post(url, json=body, headers=HEADERS, timeout=60)
            else:
                reply = requests.get(url, params=params, headers=HEADERS, timeout=60)
            reply.raise_for_status()
            answer = reply.json()
            if answer.get("errors"):
                raise ValueError(str(answer["errors"]))
            return answer
        except (requests.RequestException, ValueError) as error:
            print(f"   {website}: try {attempt} of {TRIES} failed: {str(error)[:150]}")
            if attempt < TRIES:
                time.sleep(2 * attempt)
    note_failure(website, failed)
    return None


# Papers

def paper_item(piece_id, text, paper, paper_section):
    return make_item(piece_id, "paper", "", text, "PubMed Central", paper["title"], paper["link"], paper["year"],
                     paper_section=paper_section)


def paper_items(papers):
    """Make one item for every abstract, paragraph and table row."""
    items = []
    for paper in papers:
        abstract = paper["abstract"]
        if abstract["text"]:
            items.append(paper_item(abstract["id"], abstract["text"], paper, "Abstract"))
        for section in paper["sections"]:
            for paragraph in section["paragraphs"]:
                items.append(paper_item(paragraph["id"], paragraph["text"], paper, section["heading"]))
        for table in paper["tables"]:
            for row in table["rows"]:
                text = row["text"]
                if table["title"]:
                    text = f"{table['title']}: {text}"
                if table["footnotes"]:
                    text = f"{text} Footnotes: {table['footnotes']}"
                items.append(paper_item(row["id"], text, paper, "Table"))
    return items


def attach_results(items, layer3_results):
    """Put each Layer 3 result on the item it came from. Return the number that found no item."""
    items_by_id = {item["id"]: item for item in items}
    lost = 0
    for result in layer3_results:
        item = items_by_id.get(result["source_id"])
        if item is None:
            lost += 1
        else:
            item["results"].append({field: result.get(field) for field in RESULT_FIELDS})
    return lost


def attach_genes(items, layer3_genes):
    """Write on each item which genes the NER model of Layer 3 marked in it."""
    items_by_id = {item["id"]: item for item in items}
    for gene in layer3_genes:
        for mention in gene["mentions"]:
            item = items_by_id.get(mention["source_id"])
            if item and gene["symbol"] not in item["genes"]:
                item["genes"].append(gene["symbol"])


# UniProt

def comments_of_type(record, kind):
    return [comment for comment in record.get("comments", []) if comment.get("commentType") == kind]


def texts_of(comments):
    texts = []
    for comment in comments:
        for text in comment.get("texts", []):
            texts.append(text["value"])
    return " ".join(texts)


def note_of(comment):
    texts = comment.get("note", {}).get("texts", [])
    return " ".join([text["value"] for text in texts])


def location_text(comments, name):
    places = []
    for comment in comments:
        for location in comment.get("subcellularLocations", []):
            places.append(location["location"]["value"])
    if not places:
        return f"UniProt has no subcellular location for {name}."
    text = f"UniProt says {name} is found in: {', '.join(places)}."
    notes = " ".join([note_of(comment) for comment in comments])
    if notes:
        text += f" Note: {notes}."
    return text


def disease_text(comments, name):
    diseases = []
    for comment in comments:
        disease = comment.get("disease") or {}
        parts = []
        if disease.get("acronym"):
            parts.append(f"{disease.get('diseaseId')} ({disease['acronym']})")
        elif disease.get("diseaseId"):
            parts.append(disease["diseaseId"])
        if note_of(comment):
            parts.append(note_of(comment))
        if parts:
            diseases.append(" - ".join(parts).rstrip("."))
    if not diseases:
        return f"UniProt lists no disease link for {name}."
    return f"UniProt lists these disease links for {name}: {join_list(diseases)}."


def uniprot_items(target, year, failed):
    accession = target["uniprot_id"]
    if not accession:
        note_failure("UniProt", failed)
        return []
    fields = "cc_function,cc_tissue_specificity,cc_subcellular_location,cc_disease"
    record = ask("UniProt", failed, UNIPROT_URL.format(accession), params={"fields": fields})
    if record is None:
        return []

    name = f"{target['symbol']} ({accession})"
    functions = comments_of_type(record, "FUNCTION")
    locations = comments_of_type(record, "SUBCELLULAR LOCATION")
    diseases = comments_of_type(record, "DISEASE")
    tissues = comments_of_type(record, "TISSUE SPECIFICITY")

    function_text = f"UniProt has no function annotation for {name}."
    if texts_of(functions):
        function_text = f"UniProt function of {name}: {texts_of(functions)}"
    tissue_text = f"UniProt has no tissue specificity annotation for {name}."
    if texts_of(tissues):
        tissue_text = f"UniProt tissue specificity of {name}: {texts_of(tissues)}."

    facts = [("function", "overview", function_text, functions),
             ("location", "overview", location_text(locations, name), locations),
             ("disease", "overview", disease_text(diseases, name), diseases),
             ("tissue", "expression", tissue_text, tissues)]
    items = []
    for fact, section, text, comments in facts:
        items.append(make_item(f"UNIPROT_{accession}_{fact}", "database", section, text, "UniProt",
                               f"UniProt {accession}", f"https://www.uniprot.org/uniprotkb/{accession}", year,
                               data={"comments": comments}))
    return items


# Open Targets: one function for each fact

def by_score(row):
    return (-row["score"], row["id"])    # minus, so that the highest score comes first


def association_text(rows, symbol, disease):
    disease_name = f"{disease['official_name']} ({disease['disease_id']})"
    for row in rows:
        if row["disease"]["id"] == disease["disease_id"]:
            scores = [f"{kind['id']} {short(kind['score'])}" for kind in sorted(row["datatypeScores"], key=by_score)]
            return (f"Open Targets gives {symbol} an association score of {short(row['score'])} (scale 0 to 1) with "
                    f"{disease_name}; by data type: {join_list(scores)}.")
    return f"Open Targets has no association between {symbol} and {disease_name}."


def constraint_text(rows, symbol):
    """Constraint shows if healthy people have fewer harmful changes in this gene than expected."""
    if not rows:
        return f"Open Targets has no gnomAD constraint record for {symbol}."
    lines = []
    for row in rows:
        parts = [f"{row['constraintType']}:"]
        for label, field in [("score", "score"), ("observed", "obs"), ("expected", "exp"), ("observed/expected", "oe")]:
            if row[field] is not None:
                parts.append(f"{label} {short(row[field])}")
        if row["oeLower"] is not None and row["oeUpper"] is not None:
            parts.append(f"(range {short(row['oeLower'])} to {short(row['oeUpper'])})")
        if row["upperBin6"] is not None:
            parts.append(f"bin {row['upperBin6']}")
        lines.append(" ".join(parts))
    return f"Open Targets (gnomAD) constraint for {symbol}: {join_list(lines)}."


def tractability_text(rows, symbol):
    """Tractability shows which kinds of drug could work on the target."""
    if not rows:
        return f"Open Targets has no tractability record for {symbol}."
    labels_by_drug_type = {}
    for row in rows:
        labels = labels_by_drug_type.setdefault(row["modality"], [])
        if row["value"]:
            labels.append(row["label"])
    lines = []
    for drug_type in sorted(labels_by_drug_type):
        labels = ", ".join(labels_by_drug_type[drug_type]) or "no positive bucket"
        lines.append(f"{drug_type}: {labels}")
    return f"Open Targets tractability of {symbol}: {join_list(lines)}."


def safety_text(rows, symbol):
    if not rows:
        return f"Open Targets lists no safety liability for {symbol}."
    lines = []
    for row in rows:
        effects = []
        for effect in row["effects"] or []:
            words = [word for word in [effect["direction"], effect["dosing"]] if word]
            effects.append(" ".join(words))
        details = row["datasource"]
        if effects:
            details += "; " + ", ".join(effects)
        lines.append(f"{row['event'] or 'unnamed event'} ({details})")
    return f"Open Targets lists these safety liabilities for {symbol}: {join_list(lines)}."


def depmap_text(tissues, is_essential, symbol):
    """DepMap switches genes off in cancer cells. An effect below -1 means the cells need the gene."""
    effects = []
    for tissue in tissues:
        for screen in tissue["screens"]:
            if screen["geneEffect"] is not None:
                effects.append(screen["geneEffect"])
    counts = "it has no DepMap gene effect values"
    if effects:
        needed = len([effect for effect in effects if effect < -1])
        counts = f"{needed} of {len(effects)} cancer cell lines show a gene effect below -1 (a dependency)"
    essential = "not reported"
    if is_essential is not None:
        essential = str(is_essential).lower()
    return (f"DepMap CRISPR screens of cancer cells (through Open Targets): {symbol} isEssential is {essential} and "
            f"{counts}; this only tests cancer cells, so a gene that cancer cells can live without is not proven "
            f"safe to block in the brain.")


def drugs_text(found, symbol):
    if not found["rows"]:
        return f"Open Targets lists no drug or clinical candidate for {symbol}."
    lines = []
    for row in found["rows"]:
        drug = row["drug"] or {}
        name = drug.get("name") or drug.get("id") or "unnamed drug"
        details = f"{drug.get('drugType') or 'type not stated'}; highest stage {row['maxClinicalStage']}"
        diseases = set()
        for entry in row["diseases"]:
            disease_name = (entry["disease"] or {}).get("name") or entry["diseaseFromSource"]
            if disease_name:
                diseases.add(disease_name)
        if diseases:
            details += "; for " + ", ".join(sorted(diseases))
        lines.append(f"{name} ({details})")
    return f"Open Targets lists {found['count']} drugs or clinical candidates for {symbol}: {join_list(lines)}."


def group_expression(rows):
    """Group the rows by source and unit. Keep the highest value for each tissue."""
    groups = {}
    for row in rows:
        tissue = (row["tissueBiosample"] or {}).get("biosampleName") or row["tissueBiosampleFromSource"]
        if row["celltypeBiosampleFromSource"] or row["median"] is None or not tissue:
            continue
        tissues = groups.setdefault((row["datasourceId"], row["unit"]), {})
        if tissue not in tissues or row["median"] > tissues[tissue]["median"]:
            tissues[tissue] = row
    return groups


def by_median(pair):
    tissue, row = pair
    return (-row["median"], tissue)


def expression_facts(found, symbol):
    """Return the top 10 tissues for each source."""
    groups = group_expression(found["rows"])
    if not groups:
        text = f"Open Targets has no baseline tissue expression value for {symbol}."
        return [("expression", "expression", text, {"baselineExpression": found})]
    facts = []
    used_names = []
    for source, unit in sorted(groups):
        tissues = groups[(source, unit)]
        top = sorted(tissues.items(), key=by_median)[:TOP_TISSUES]
        values = ", ".join([f"{tissue} {short(row['median'])}" for tissue, row in top])
        text = (f"Open Targets baseline expression of {symbol} from {source}: top {len(top)} of {len(tissues)} "
                f"tissues by median ({unit}): {values}.")
        name = f"expression_{source}".replace(" ", "_")
        while name in used_names:
            name += "_2"
        used_names.append(name)
        facts.append((name, "expression", text, {"rows": [row for tissue, row in top]}))
    return facts


def ask_open_targets(query, target, failed, disease_id=None):
    variables = {"id": target["ensembl_id"]}
    if disease_id:
        variables["disease"] = [disease_id]
    answer = ask("Open Targets", failed, OPENTARGETS_URL, body={"query": query, "variables": variables})
    if answer is None:
        return None
    if not answer["data"]["target"]:
        note_failure("Open Targets", failed)
        return None
    return answer["data"]["target"]


def opentargets_items(target, disease, year, failed):
    ensembl_id = target["ensembl_id"]
    symbol = target["symbol"]
    if not ensembl_id:
        note_failure("Open Targets", failed)
        return []

    # Each fact is (name, dossier section, text, data). Four small questions are asked,
    # so one failure does not lose all the facts.
    facts = []
    if disease:
        answer = ask_open_targets(ASSOCIATION_QUERY, target, failed, disease["disease_id"])
        if answer:
            found = answer["associatedDiseases"]
            facts.append(("association", "genetic_evidence", association_text(found["rows"], symbol, disease),
                          {"associatedDiseases": found}))

    answer = ask_open_targets(CORE_QUERY, target, failed)
    if answer:
        constraint = answer["geneticConstraint"]
        tractability = answer["tractability"]
        safety = answer["safetyLiabilities"]
        depmap = answer["depMapEssentiality"] or []
        essential = answer["isEssential"]
        facts.append(("constraint", "genetic_evidence", constraint_text(constraint, symbol),
                      {"geneticConstraint": constraint}))
        facts.append(("tractability", "tractability", tractability_text(tractability, symbol),
                      {"tractability": tractability}))
        facts.append(("safety", "safety", safety_text(safety, symbol), {"safetyLiabilities": safety}))
        facts.append(("depmap", "safety", depmap_text(depmap, essential, symbol),
                      {"isEssential": essential, "depMapEssentiality": depmap}))

    answer = ask_open_targets(DRUGS_QUERY, target, failed)
    if answer:
        found = answer["drugAndClinicalCandidates"]
        facts.append(("drugs", "pipeline", drugs_text(found, symbol), {"drugAndClinicalCandidates": found}))

    answer = ask_open_targets(EXPRESSION_QUERY, target, failed)
    if answer:
        facts += expression_facts(answer["baselineExpression"], symbol)

    items = []
    for name, section, text, data in facts:
        items.append(make_item(f"OPENTARGETS_{ensembl_id}_{name}", "database", section, text, "Open Targets",
                               f"Open Targets {ensembl_id}", f"https://platform.opentargets.org/target/{ensembl_id}",
                               year, data=data))
    return items


# ClinicalTrials.gov

def trial_item(study, year):
    details = study["protocolSection"]
    trial_id = details["identificationModule"]["nctId"]
    title = details["identificationModule"].get("briefTitle", "no title")
    status = details.get("statusModule", {}).get("overallStatus", "not stated")
    phase = "/".join(details.get("designModule", {}).get("phases", [])) or "not stated"
    text = f"ClinicalTrials.gov trial {trial_id}: {title}. Status: {status}. Phase: {phase}."
    return make_item(f"CLINICALTRIALS_{trial_id}", "database", "pipeline", text, "ClinicalTrials.gov",
                     f"ClinicalTrials.gov {trial_id}", f"https://clinicaltrials.gov/study/{trial_id}", year,
                     data={"study": study})


def trial_items(target, disease, year, failed):
    symbol = target["symbol"]
    params = {"query.term": f'"{symbol}" OR "{target["full_name"]}"', "pageSize": MAX_TRIALS, "countTotal": "true",
              "fields": "NCTId|BriefTitle|OverallStatus|Phase"}
    condition = ""
    if disease:
        params["query.cond"] = disease["official_name"]
        condition = f" with the condition {disease['official_name']}"

    answer = ask("ClinicalTrials.gov", failed, TRIALS_URL, params=params)
    if answer is None:
        return []
    studies = answer.get("studies", [])
    if not studies:
        text = (f"ClinicalTrials.gov lists no trial for {symbol}{condition} "
                f"(searched on the symbol and the full name).")
        return [make_item(f"CLINICALTRIALS_{symbol}_notrials", "database", "pipeline", text, "ClinicalTrials.gov",
                          "ClinicalTrials.gov search", f"https://clinicaltrials.gov/search?term={symbol}", year,
                          data={"search": params})]
    total = answer.get("totalCount", len(studies))
    if total > len(studies):
        print(f"   ClinicalTrials.gov: {total} trials found, the first {len(studies)} were kept")
    return [trial_item(study, year) for study in studies]


# Vector database

def split_into_chunks(text):
    """Cut a long text into chunks of 120 words. A short text stays whole."""
    words = text.split()
    chunks = [" ".join(words[:CHUNK_WORDS])]
    start = 0
    while start + CHUNK_WORDS < len(words):
        start += CHUNK_STEP
        chunks.append(" ".join(words[start:start + CHUNK_WORDS]))
    return chunks


def make_chunks(items, symbol):
    """Every chunk remembers which item it came from, so a claim can still be traced to its paragraph."""
    chunks = []
    for item in items:
        for number, text in enumerate(split_into_chunks(item["text"]), start=1):
            details = {"item_id": item["id"], "kind": item["kind"], "dossier_section": item["dossier_section"],
                       "paper_section": item["paper_section"], "target_marked": symbol in item["genes"]}
            chunks.append({"id": f"{item['id']}_chunk{number}", "text": text, "details": details})
    return chunks


def open_vector_db(run_folder):
    settings = Settings(anonymized_telemetry=False)    # do not send usage data to ChromaDB
    return chromadb.PersistentClient(path=str(Path(run_folder) / "vector_db"), settings=settings)


def build_vector_db(run_folder, items, symbol):
    chunks = make_chunks(items, symbol)
    database = open_vector_db(run_folder)
    if COLLECTION in [collection.name for collection in database.list_collections()]:
        database.delete_collection(COLLECTION)    # start fresh, so no old chunks stay behind
    collection = database.create_collection(COLLECTION, configuration={"hnsw": {"space": "cosine"}},
                                            embedding_function=None)    # we make the vectors ourselves

    print(f"   Making vectors for {len(chunks)} chunks (this takes a few minutes)...", flush=True)
    model = SentenceTransformer(MEANING_MODEL)
    for start in range(0, len(chunks), BATCH):
        batch = chunks[start:start + BATCH]
        texts = [chunk["text"] for chunk in batch]
        vectors = model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
        collection.add(ids=[chunk["id"] for chunk in batch], documents=texts, embeddings=vectors,
                       metadatas=[chunk["details"] for chunk in batch])
        print(f"   {start + len(batch)} of {len(chunks)} chunks saved", flush=True)

    if collection.count() != len(chunks):
        raise RuntimeError(f"the vector database has {collection.count()} chunks but should have {len(chunks)}")


# Run

def check_items(items, lost):
    """Print a warning if something is wrong with the items."""
    ids = [item["id"] for item in items]
    incomplete = [item["id"] for item in items if not (item["text"] and item["source_name"] and item["link"])]
    if lost:
        print(f"   WARNING: {lost} Layer 3 results have a source ID that is not in Layer 2")
    if len(ids) != len(set(ids)):
        print("   WARNING: some IDs appear twice")
    if incomplete:
        print(f"   WARNING: {len(incomplete)} items have no text, source or link, for example {incomplete[0]}")


def run_layer4(run_folder):
    run_folder = Path(run_folder)
    layer1 = read_json(run_folder / "layer1_papers.json")
    layer3 = read_json(run_folder / "layer3_evidence.json")
    papers = [read_json(file) for file in sorted((run_folder / "layer2_papers").glob("*.json"))]
    if not papers:
        raise FileNotFoundError(f"no papers were found in {run_folder / 'layer2_papers'}")
    target = layer1["target"]
    disease = layer1["disease"]

    items = paper_items(papers)
    paper_count = len(items)
    lost = attach_results(items, layer3["results"])
    attach_genes(items, layer3["genes"])
    print(f"   {paper_count} items from {len(papers)} papers, with {len(layer3['results'])} Layer 3 results")

    today = date.today()
    year = str(today.year)
    failed = []
    items += uniprot_items(target, year, failed)
    items += opentargets_items(target, disease, year, failed)
    items += trial_items(target, disease, year, failed)
    print(f"   {len(items) - paper_count} items from databases")
    check_items(items, lost)

    knowledge_base = {"built_on": today.isoformat(), "target": target, "disease": disease,
                      "databases_that_failed": failed, "items": items}
    text = json.dumps(knowledge_base, indent=2, ensure_ascii=False)
    (run_folder / "layer4_knowledge_base.json").write_text(text, encoding="utf-8")
    print(f"   Saved {len(items)} items")
    build_vector_db(run_folder, items, target["symbol"])


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Give one run folder, for example: python layer4_build_knowledge_base.py path/to/run_folder")
    try:
        run_layer4(sys.argv[1])
    except Exception as error:
        sys.exit(f"\nSTOPPED: {error}")
