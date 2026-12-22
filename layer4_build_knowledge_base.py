"""LAYER 4: build the knowledge base.

Reads the files from Layers 1 to 3 in one run folder, writes layer4_knowledge_base.json
and builds a vector database from it (folder vector_db). Needs: pip install chromadb sentence-transformers
Every paper piece and every database fact becomes one "item", and all items have the same fields.

    python layer4_build_knowledge_base.py path/to/run_folder               build both
    python layer4_build_knowledge_base.py path/to/run_folder "question"    search

The file is built in seven steps. Each step has its own function:
    4.1 load_inputs       read the Layer 1, 2 and 3 files
    4.2 paper_items       one item for every abstract, paragraph and table row
    4.3 attach_results    put each Layer 3 result on the item with the same source_id
    4.4 uniprot_items     facts from UniProt
    4.5 opentargets_items facts from Open Targets
    4.6 trial_items       trials from ClinicalTrials.gov
    4.7 run_layer4        put everything together, run the checks, save the file
"""
import json
import sys
import time
from datetime import date
from pathlib import Path

import requests

TRIES = 3        # how many times we ask a website before we give up
WAIT = 2         # seconds to wait after a failed try (2, then 4)
HEADERS = {"User-Agent": "RAG-Dossier-Layer4"}
UNIPROT_URL = "https://rest.uniprot.org/uniprotkb/{}.json"
OPENTARGETS_URL = "https://api.platform.opentargets.org/api/v4/graphql"
TRIALS_URL = "https://clinicaltrials.gov/api/v2/studies"
MAX_LISTED = 15  # longest list we write into one sentence
MAX_TRIALS = 25


# ---------- Small helpers ----------

def read_json(path):
    if not path.exists():
        raise FileNotFoundError(f"{path.name} is missing from {path.parent}")
    return json.loads(path.read_text(encoding="utf-8"))


def make_item(item_id, kind, section, text, source, title, link, year,
              paper_section="", results=None, data=None):
    """One item. The fields and their order are the ones in the build instructions."""
    return {"id": item_id, "kind": kind, "dossier_section": section, "text": text,
            "source_name": source, "title": title, "year": year, "link": link,
            "paper_section": paper_section, "results": results or [], "data": data or {}}


def ask(website, what, call, failed):
    """Run call() up to 3 times. Gives back its answer, or None if the website never answered."""
    for attempt in range(1, TRIES + 1):
        try:
            return call()
        except (requests.RequestException, ValueError, KeyError, TypeError) as error:
            print(f"   {website} ({what}): try {attempt} of {TRIES} failed: {str(error)[:150]}")
            if attempt < TRIES:
                time.sleep(WAIT * attempt)
    print(f"   {website} ({what}): NOT WORKING. No facts were taken from it for this part.")
    if website not in failed:
        failed.append(website)
    return None


def say(label, value):
    """'score 0.5', or nothing when the database gave no value. The value is never rounded."""
    return "" if value is None else f"{label} {value}"


def listed(parts, limit=MAX_LISTED):
    """Join parts with semicolons. A long list is cut and says how many are left out."""
    parts = [p for p in parts if p]
    text = "; ".join(parts[:limit])
    return text + (f"; and {len(parts) - limit} more" if len(parts) > limit else "")


# ---------- 4.1 Read the Layer 1, 2 and 3 files ----------

def load_inputs(run):
    layer1 = read_json(run / "layer1_papers.json")
    layer3 = read_json(run / "layer3_evidence.json")
    report = read_json(run / "layer2_report.json")
    files = sorted((run / "layer2_papers").glob("*.json"))
    if not files:
        raise FileNotFoundError(f"no paper files were found in {run / 'layer2_papers'}")
    papers = [read_json(f) for f in files]
    for key in ("target", "disease", "papers"):
        if key not in layer1:
            raise ValueError(f"layer1_papers.json has no '{key}'")
    if "results" not in layer3:
        raise ValueError("layer3_evidence.json has no 'results'")
    used = sum(1 for r in report if r.get("used")) if isinstance(report, list) else None
    print(f"   Read {len(papers)} papers and {len(layer3['results'])} Layer 3 results")
    if used is not None and used != len(papers):
        print(f"   WARNING: layer2_report.json says {used} papers were used, but {len(papers)} paper files exist")
    return layer1, papers, layer3


# ---------- 4.2 One item for every abstract, paragraph and table row ----------

def paper_items(papers):
    items = []
    for paper in papers:
        common = {"source": "PubMed Central", "title": paper["title"], "link": paper["link"], "year": paper["year"]}
        abstract = paper.get("abstract") or {}
        if abstract.get("text"):
            items.append(make_item(abstract["id"], "paper", "", abstract["text"], paper_section="Abstract", **common))
        for section in paper.get("sections", []):
            for p in section.get("paragraphs", []):
                if p.get("text"):
                    items.append(make_item(p["id"], "paper", "", p["text"], paper_section=section["heading"], **common))
        for table in paper.get("tables", []):
            for row in table.get("rows", []):
                # a table row starts with the table title and ends with the footnotes
                text = (f"{table['title']}: " if table.get("title") else "") + row["text"]
                if table.get("footnotes"):
                    text += f" Footnotes: {table['footnotes']}"
                items.append(make_item(row["id"], "paper", "", text, paper_section="Table", **common))
    return items


def count_pieces(papers):
    """Counts the pieces with text in Layer 2, so the result can be checked."""
    total = 0
    for paper in papers:
        total += 1 if (paper.get("abstract") or {}).get("text") else 0
        total += sum(1 for s in paper.get("sections", []) for p in s.get("paragraphs", []) if p.get("text"))
        total += sum(len(t.get("rows", [])) for t in paper.get("tables", []))
    return total


# ---------- 4.3 Put each Layer 3 result on its item ----------

RESULT_FIELDS = ("genes", "relation", "statement", "lost_or_mutated", "study_type", "sentence")


def attach_results(items, layer3_results):
    by_id = {item["id"]: item for item in items}
    lost = []
    for result in layer3_results:
        item = by_id.get(result["source_id"])
        if item is None:
            lost.append(result["source_id"])
        else:
            item["results"].append({field: result.get(field) for field in RESULT_FIELDS})
    if lost:
        print(f"   WARNING: {len(lost)} Layer 3 results have a source_id that is not in Layer 2, for example: "
              f"{', '.join(sorted(set(lost))[:5])}")
    return lost


# ---------- 4.4 UniProt ----------

def uniprot_items(target, today, failed):
    accession, symbol = target.get("uniprot_id"), target["symbol"]
    if not accession:
        print("   UniProt: Layer 1 has no uniprot_id for this target, so UniProt was skipped")
        failed.append("UniProt")
        return []

    def call():
        reply = requests.get(UNIPROT_URL.format(accession), headers=HEADERS, timeout=30, params={
            "fields": "cc_function,cc_tissue_specificity,cc_subcellular_location,cc_disease"})
        reply.raise_for_status()
        return reply.json()

    record = ask("UniProt", accession, call, failed)
    if record is None:
        return []
    comments = record.get("comments", [])
    link, title = f"https://www.uniprot.org/uniprotkb/{accession}", f"UniProt {accession}"

    def of_type(kind):
        return [c for c in comments if c.get("commentType") == kind]

    def note_of(comment):
        return " ".join(t["value"] for t in comment.get("note", {}).get("texts", []))

    def item(fact, section, text, found):
        return make_item(f"UNIPROT_{accession}_{fact}", "database", section, text, "UniProt", title, link,
                         today, data={"comments": found})

    function = of_type("FUNCTION")
    texts = [t["value"] for c in function for t in c.get("texts", [])]
    text = (f"UniProt function of {symbol} ({accession}): {' '.join(texts)}" if texts
            else f"UniProt has no function annotation for {symbol} ({accession}).")
    items = [item("function", "overview", text, function)]

    place = of_type("SUBCELLULAR LOCATION")
    spots = [loc["location"]["value"] for c in place for loc in c.get("subcellularLocations", [])]
    notes = " ".join(note_of(c) for c in place)
    text = (f"UniProt says {symbol} ({accession}) is found in: {', '.join(spots)}." + (f" Note: {notes}." if notes else "")
            if spots else f"UniProt has no subcellular location for {symbol} ({accession}).")
    items.append(item("location", "overview", text, place))

    diseases = of_type("DISEASE")
    pieces = []
    for c in diseases:
        d = c.get("disease")
        name = f"{d.get('diseaseId')} ({d['acronym']})" if d and d.get("acronym") else (d or {}).get("diseaseId")
        pieces.append(" - ".join(p for p in (name, note_of(c)) if p).rstrip("."))
    text = (f"UniProt lists these disease links for {symbol} ({accession}): {listed(pieces)}." if pieces
            else f"UniProt lists no disease link for {symbol} ({accession}).")
    items.append(item("disease", "overview", text, diseases))

    tissue = of_type("TISSUE SPECIFICITY")
    texts = [t["value"] for c in tissue for t in c.get("texts", [])]
    text = (f"UniProt tissue specificity of {symbol} ({accession}): {' '.join(texts)}." if texts
            else f"UniProt has no tissue specificity annotation for {symbol} ({accession}).")
    items.append(item("tissue", "expression", text, tissue))
    return items


# ---------- 4.5 Open Targets ----------

# One small question for each group of facts, so one failure does not lose the others.
Q_CORE = """query($id: String!) { target(ensemblId: $id) {
  geneticConstraint { constraintType score exp obs oe oeLower oeUpper upperBin6 }
  tractability { label modality value }
  safetyLiabilities { event datasource effects { direction dosing } }
  isEssential
  depMapEssentiality { tissueName screens { geneEffect } }
} }"""
Q_ASSOCIATION = """query($id: String!, $disease: [String!]) { target(ensemblId: $id) {
  associatedDiseases(Bs: $disease) { count rows { score disease { id name } datatypeScores { id score } } }
} }"""
Q_DRUGS = """query($id: String!) { target(ensemblId: $id) {
  drugAndClinicalCandidates { count rows { maxClinicalStage drug { id name drugType }
    diseases { diseaseFromSource disease { name } } } }
} }"""
Q_EXPRESSION = """query($id: String!) { target(ensemblId: $id) {
  baselineExpression(page: {index: 0, size: 3000}) { count rows {
    unit datasourceId median tissueBiosampleFromSource celltypeBiosampleFromSource
    tissueBiosample { biosampleName } } }
} }"""


def open_targets(query, ensembl_id, extra=None):
    variables = {"id": ensembl_id}
    variables.update(extra or {})
    reply = requests.post(OPENTARGETS_URL, json={"query": query, "variables": variables}, headers=HEADERS, timeout=60)
    reply.raise_for_status()
    answer = reply.json()
    if answer.get("errors"):
        raise ValueError("Open Targets said: " + str(answer["errors"])[:150])
    if not (answer.get("data") or {}).get("target"):
        raise ValueError(f"Open Targets has no target {ensembl_id}")
    return answer["data"]["target"]


def opentargets_items(target, disease, today, failed):
    ensembl, symbol = target.get("ensembl_id"), target["symbol"]
    if not ensembl:
        print("   Open Targets: Layer 1 has no ensembl_id for this target, so Open Targets was skipped")
        failed.append("Open Targets")
        return []
    link, title = f"https://platform.opentargets.org/target/{ensembl}", f"Open Targets {ensembl}"

    def item(fact, section, text, data):
        return make_item(f"OPENTARGETS_{ensembl}_{fact}", "database", section, text, "Open Targets",
                         title, link, today, data=data)

    items = []

    # Disease score. Skipped when no disease was given.
    if disease and disease.get("disease_id"):
        got = ask("Open Targets", "association", lambda: open_targets(
            Q_ASSOCIATION, ensembl, {"disease": [disease["disease_id"]]}), failed)
        if got is not None:
            rows = [r for r in got["associatedDiseases"]["rows"] if r["disease"]["id"] == disease["disease_id"]]
            name = disease["official_name"]
            if rows:
                kinds = sorted(rows[0]["datatypeScores"], key=lambda s: (-s["score"], s["id"]))
                text = (f"Open Targets gives {symbol} an association score of {rows[0]['score']} (scale 0 to 1) with "
                        f"{name} ({disease['disease_id']}); by data type: "
                        f"{listed([say(k['id'], k['score']) for k in kinds])}.")
            else:
                text = f"Open Targets has no association between {symbol} and {name} ({disease['disease_id']})."
            items.append(item("association", "genetic_evidence", text, {"associatedDiseases": got["associatedDiseases"]}))

    # Constraint, tractability, safety and DepMap
    got = ask("Open Targets", "constraint, tractability, safety", lambda: open_targets(Q_CORE, ensembl), failed)
    if got is not None:
        found = got["geneticConstraint"]
        parts = []
        for c in found:
            span = f"(range {c['oeLower']} to {c['oeUpper']})" if c.get("oeLower") is not None and c.get("oeUpper") is not None else ""
            parts.append(" ".join(p for p in (f"{c['constraintType']}:", say("score", c.get("score")),
                                              say("observed", c.get("obs")), say("expected", c.get("exp")),
                                              say("observed/expected", c.get("oe")), span,
                                              say("bin", c.get("upperBin6"))) if p))
        text = (f"Open Targets (gnomAD) constraint for {symbol}: {listed(parts)}." if parts
                else f"Open Targets has no gnomAD constraint record for {symbol}.")
        items.append(item("constraint", "genetic_evidence", text, {"geneticConstraint": found}))

        found = got["tractability"]
        groups = {}
        for t in found:
            groups.setdefault(t["modality"], [])
            if t["value"]:
                groups[t["modality"]].append(t["label"])
        parts = [f"{m}: {', '.join(labels) if labels else 'no positive bucket'}" for m, labels in sorted(groups.items())]
        text = (f"Open Targets tractability of {symbol}: {listed(parts)}." if parts
                else f"Open Targets has no tractability record for {symbol}.")
        items.append(item("tractability", "tractability", text, {"tractability": found}))

        found = got["safetyLiabilities"]
        parts = []
        for s in found:
            effects = ", ".join(" ".join(p for p in (e.get("direction"), e.get("dosing")) if p) for e in s.get("effects") or [])
            parts.append(f"{s.get('event') or 'unnamed event'} ({s['datasource']}" + (f"; {effects}" if effects else "") + ")")
        text = (f"Open Targets lists these safety liabilities for {symbol}: {listed(parts)}." if parts
                else f"Open Targets lists no safety liability for {symbol}.")
        items.append(item("safety", "safety", text, {"safetyLiabilities": found}))

        found = got["depMapEssentiality"] or []
        effects = [s["geneEffect"] for tissue in found for s in tissue["screens"] if s.get("geneEffect") is not None]
        essential = "not reported" if got["isEssential"] is None else str(got["isEssential"]).lower()
        counts = (f"{sum(1 for e in effects if e < -1)} of {len(effects)} cancer cell lines show a gene effect below -1 (a dependency)"
                  if effects else "it has no DepMap gene effect values")
        text = (f"DepMap CRISPR screens of cancer cells (through Open Targets): {symbol} isEssential is {essential} and "
                f"{counts}; this only tests cancer cells, so a gene that cancer cells can live without is not proven "
                f"safe to block in the brain.")
        items.append(item("depmap", "safety", text, {"isEssential": got["isEssential"], "depMapEssentiality": found}))

    # Drugs and clinical candidates
    got = ask("Open Targets", "drugs", lambda: open_targets(Q_DRUGS, ensembl), failed)
    if got is not None:
        found = got["drugAndClinicalCandidates"]
        parts = []
        for r in found["rows"]:
            drug = r.get("drug") or {}
            names = [(d.get("disease") or {}).get("name") or d.get("diseaseFromSource") for d in r["diseases"]]
            parts.append(f"{drug.get('name') or drug.get('id') or 'unnamed drug'} ({drug.get('drugType') or 'type not stated'}; "
                         f"highest stage {r['maxClinicalStage']}" + (f"; for {', '.join(sorted(set(n for n in names if n)))}" if any(names) else "") + ")")
        text = (f"Open Targets lists {found['count']} drugs or clinical candidates for {symbol}: {listed(parts)}." if parts
                else f"Open Targets lists no drug or clinical candidate for {symbol}.")
        items.append(item("drugs", "pipeline", text, {"drugAndClinicalCandidates": found}))

    # Baseline expression: the top 10 tissues for each data source and unit
    got = ask("Open Targets", "expression", lambda: open_targets(Q_EXPRESSION, ensembl), failed)
    if got is not None:
        found = got["baselineExpression"]
        if found["count"] > len(found["rows"]):
            print(f"   WARNING: Open Targets has {found['count']} expression rows, only {len(found['rows'])} were read")
        groups = {}
        for r in found["rows"]:
            name = (r.get("tissueBiosample") or {}).get("biosampleName") or r.get("tissueBiosampleFromSource")
            if r.get("celltypeBiosampleFromSource") or r.get("median") is None or not name:
                continue  # cell type rows and empty values are left out
            best = groups.setdefault((r["datasourceId"], r["unit"]), {})
            if name not in best or r["median"] > best[name][0]:
                best[name] = (r["median"], r)
        if not groups:
            items.append(item("expression", "expression",
                              f"Open Targets has no baseline tissue expression value for {symbol}.", {"baselineExpression": found}))
        used_ids = set()
        for (source, unit), best in sorted(groups.items()):
            top = sorted(best.items(), key=lambda pair: (-pair[1][0], pair[0]))[:10]
            fact = f"expression_{source}".replace(" ", "_")
            while fact in used_ids:
                fact += "_2"
            used_ids.add(fact)
            values = ", ".join(f"{name} {value}" for name, (value, _) in top)
            text = (f"Open Targets baseline expression of {symbol} from {source}: top {len(top)} of {len(best)} tissues by "
                    f"median ({unit}): {values}.")
            items.append(item(fact, "expression", text, {"rows": [row for _, (_, row) in top]}))
    return items


# ---------- 4.6 ClinicalTrials.gov ----------

def trial_items(target, disease, today, failed):
    symbol, full_name = target["symbol"], target.get("full_name")
    term = " OR ".join(f'"{n}"' for n in (symbol, full_name) if n)
    params = {"query.term": term, "pageSize": MAX_TRIALS, "countTotal": "true",
              "fields": "NCTId|BriefTitle|OverallStatus|Phase"}
    if disease:
        params["query.cond"] = disease["official_name"]

    def call():
        reply = requests.get(TRIALS_URL, params=params, headers=HEADERS, timeout=30)
        reply.raise_for_status()
        return reply.json()

    answer = ask("ClinicalTrials.gov", symbol, call, failed)
    if answer is None:
        return []
    studies = answer.get("studies", [])
    items = []
    for study in studies:
        section = study["protocolSection"]
        nct = section["identificationModule"]["nctId"]
        title = section["identificationModule"].get("briefTitle", "no title")
        status = section.get("statusModule", {}).get("overallStatus", "not stated")
        phase = "/".join(section.get("designModule", {}).get("phases", [])) or "not stated"
        items.append(make_item(f"CLINICALTRIALS_{nct}", "database", "pipeline",
                               f"ClinicalTrials.gov trial {nct}: {title}. Status: {status}. Phase: {phase}.",
                               "ClinicalTrials.gov", f"ClinicalTrials.gov {nct}", f"https://clinicaltrials.gov/study/{nct}",
                               today, data={"study": study}))
    total = answer.get("totalCount", len(studies))
    if total > len(studies):
        print(f"   ClinicalTrials.gov: {total} trials found, the first {len(studies)} were kept")
    if not studies:
        where = f" with the condition {disease['official_name']}" if disease else ""
        items.append(make_item(f"CLINICALTRIALS_{symbol}_notrials", "database", "pipeline",
                               f"ClinicalTrials.gov lists no trial for {symbol}{where} (searched on the symbol and the full name).",
                               "ClinicalTrials.gov", "ClinicalTrials.gov search", f"https://clinicaltrials.gov/search?term={symbol}",
                               today, data={"search": params}))
    return items


# ---------- 4.7 Put everything together, check it and save it ----------

def run_checks(items, papers, layer3, lost):
    """The checks that code can do. Two more checks must be done by hand (printed at the end)."""
    paper_count = sum(1 for i in items if i["kind"] == "paper")
    attached = sum(len(i["results"]) for i in items)
    ids = [i["id"] for i in items]
    empty = [i["id"] for i in items if not (i["text"] and i["source_name"] and i["link"])]
    checks = [
        (paper_count == count_pieces(papers), f"paper items ({paper_count}) = abstracts + paragraphs + table rows in Layer 2 ({count_pieces(papers)})"),
        (not lost and attached == len(layer3["results"]), f"Layer 3 results attached ({attached} of {len(layer3['results'])})"),
        (len(ids) == len(set(ids)), "no ID appears twice"),
        (not empty, "every item has text, source_name and a link" + (f" (missing: {empty[:3]})" if empty else "")),
    ]
    print("\n   CHECKS")
    for ok, name in checks:
        print(f"   [{'PASS' if ok else 'FAIL'}] {name}")
    print("   [BY HAND] Pick 5 database facts and compare them with the website (UniProt, Open Targets, ClinicalTrials.gov).")
    print("   [BY HAND] Switch the internet off and run again: failed databases must be listed and paper items still saved.")
    return all(ok for ok, _ in checks)


def run_layer4(run_folder):
    run = Path(run_folder)
    today, failed = date.today(), []
    print("   4.1 Reading the Layer 1, 2 and 3 files")
    layer1, papers, layer3 = load_inputs(run)
    target, disease = layer1["target"], layer1["disease"]

    print("   4.2 Making the paper items")
    items = paper_items(papers)
    print(f"       {len(items)} paper items")

    print("   4.3 Attaching the Layer 3 results")
    lost = attach_results(items, layer3["results"])

    year = str(today.year)
    print("   4.4 UniProt")
    items += uniprot_items(target, year, failed)
    print("   4.5 Open Targets")
    items += opentargets_items(target, disease, year, failed)
    print("   4.6 ClinicalTrials.gov")
    items += trial_items(target, disease, year, failed)

    print("   4.7 Checking and saving")
    run_checks(items, papers, layer3, lost)
    knowledge_base = {"built_on": today.isoformat(), "target": target, "disease": disease,
                      "databases_that_failed": failed, "items": items}
    (run / "layer4_knowledge_base.json").write_text(
        json.dumps(knowledge_base, indent=2, ensure_ascii=False), encoding="utf-8")
    databases = sum(1 for i in items if i["kind"] == "database")
    print(f"\n   Saved {len(items)} items ({len(items) - databases} paper, {databases} database)."
          + (f" Databases that failed: {', '.join(failed)}" if failed else ""))


# ---------- 4.8 Vector database ----------

MODEL = "NeuML/pubmedbert-base-embeddings"  # trained for medical literature
BATCH = 100


def load_items(run):
    kb = json.loads((run / "layer4_knowledge_base.json").read_text(encoding="utf-8"))
    return {item["id"]: item for item in kb["items"]}


def open_db(run):
    import chromadb
    from chromadb.utils import embedding_functions

    client = chromadb.PersistentClient(path=str(run / "vector_db"))
    embed = embedding_functions.SentenceTransformerEmbeddingFunction(model_name=MODEL)
    return client, embed


def build(run):
    run = Path(run)
    items = list(load_items(run).values())
    client, embed = open_db(run)
    try:
        client.delete_collection("knowledge")  # start fresh so no old items remain
    except Exception:
        pass  # first run: there is nothing to delete
    collection = client.create_collection(
        "knowledge", embedding_function=embed, metadata={"hnsw:space": "cosine"})

    for start in range(0, len(items), BATCH):
        batch = items[start:start + BATCH]
        collection.add(
            ids=[i["id"] for i in batch],
            documents=[i["text"] for i in batch],
            # Chroma metadata must be simple values. "results" and "data" stay in the JSON.
            metadatas=[{key: str(i.get(key) or "") for key in
                        ("kind", "dossier_section", "source_name", "title", "year", "link", "paper_section")}
                       for i in batch])

    print(f"Indexed {collection.count()} of {len(items)} items")


def search(run, question, n=5, where=None):
    """Return the n closest items, in full. Example filter: where={"kind": "paper"}"""
    run = Path(run)
    items = load_items(run)
    client, embed = open_db(run)
    collection = client.get_collection("knowledge", embedding_function=embed)
    found = collection.query(query_texts=[question], n_results=n, where=where)
    return [items[item_id] for item_id in found["ids"][0]]


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        sys.exit('Usage: python layer4_build_knowledge_base.py run_folder ["question"]')
    try:
        if len(sys.argv) == 2:
            run_layer4(sys.argv[1])
            print("\n   4.8 Building the vector database")
            build(sys.argv[1])
        else:
            for item in search(sys.argv[1], sys.argv[2]):
                print(f"\n[{item['id']}] {item['source_name']} {item['link']}\n{item['text'][:300]}")
    except Exception as error:
        sys.exit(f"\nSTOPPED: {error}")
