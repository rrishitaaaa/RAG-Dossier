"""LAYER 1: find open access papers about a gene or protein (and a disease, if given).

Steps:
1. Match the typed name to its official gene.
2. Match the typed disease to its official name.
3. Search PubMed, Europe PMC and OpenAlex for open access papers.
4. Remove copies, retracted papers and papers that are off topic.
5. Save the list in layer1_papers.json.
"""
import csv
import json
import re
import time
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

import requests

GENE_LIST_URL = "https://storage.googleapis.com/public-download-files/hgnc/tsv/tsv/hgnc_complete_set.txt"
OPEN_TARGETS_URL = "https://api.platform.opentargets.org/graphql"
PUBMED_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
EUROPE_PMC_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
OPENALEX_URL = "https://api.openalex.org/works"

# Columns of the official gene list that hold names, in the order we trust them.
NAME_COLUMNS = ["symbol", "uniprot_ids", "name", "alias_symbol", "prev_symbol", "alias_name", "prev_name"]

# Words too general to prove that a paper is about our disease.
GENERAL_WORDS = {"disorder", "disease", "syndrome", "spectrum", "type", "cell", "small", "non-small",
                 "large", "acute", "chronic", "familial", "primary", "cancer", "carcinoma", "tumor",
                 "tumour", "neoplasm", "early", "late", "onset", "with", "related", "associated"}


def ask(url, params=None, body=None):
    """Send a request to a website. Try 3 times, because websites sometimes fail briefly."""
    for attempt in range(3):
        try:
            if body:
                reply = requests.post(url, json=body, timeout=30)
            else:
                reply = requests.get(url, params=params, timeout=30)
            reply.raise_for_status()
            return reply
        except requests.RequestException:
            if attempt == 2:
                raise
            time.sleep(3)


# ---------- Step 1: the gene or protein ----------

def simple(name):
    """Make names comparable: 'PSD-95', 'psd 95' and 'PSD95' all become 'PSD95'."""
    return re.sub(r"[\s\-]+", "", name or "").upper()


def load_gene_list(folder):
    """Download the official HGNC gene list once, then read it from the computer.
    Returns {"symbol": {"SHANK3": [gene]}, "alias_symbol": {"PSD95": [gene]}, ...}"""
    file = Path(folder) / "hgnc_gene_list.txt"
    if not file.exists():
        print("   Downloading the official gene list (first time only)...")
        content = ask(GENE_LIST_URL).content
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(content)

    gene_list = {column: {} for column in NAME_COLUMNS}
    csv.field_size_limit(10_000_000)
    with open(file, encoding="utf-8", newline="") as handle:
        for gene in csv.DictReader(handle, delimiter="\t"):
            for column in NAME_COLUMNS:
                for name in {simple(n) for n in (gene[column] or "").split("|")}:
                    if name:
                        gene_list[column].setdefault(name, []).append(gene)
    return gene_list


def genes_called(name, gene_list):
    """Return every gene that has this name. An official symbol always wins over other names."""
    name = simple(name)
    for columns in (["symbol"], ["uniprot_ids"], ["name"], ["alias_symbol", "prev_symbol"],
                    ["alias_name", "prev_name"]):
        found = {g["hgnc_id"]: g for column in columns for g in gene_list[column].get(name, [])}
        if found:
            return list(found.values())
    return []


def find_target(typed_name, gene_list):
    """Turn a gene name, protein name or UniProt ID into one official gene. Never guess."""
    typed_name = re.sub(r"\s+(gene|protein)$", "", typed_name.strip(), flags=re.I)  # "BDNF protein" -> "BDNF"
    genes = genes_called(typed_name, gene_list)
    if not genes:
        raise ValueError(f"'{typed_name}' is not a known human gene or protein. Check the spelling. "
                         "A disease cannot be used on its own.")
    if len(genes) > 1:
        options = ", ".join(f"{g['symbol']} ({g['name']})" for g in genes)
        raise ValueError(f"'{typed_name}' can mean more than one gene. Run again with one of these: {options}")

    gene = genes[0]
    # Other names to search with. Very short ones and ones shared with other genes would find wrong papers.
    others = [n for n in gene["alias_symbol"].split("|") + gene["prev_symbol"].split("|")
              if (len(n) >= 4 or re.fullmatch(r"[A-Za-z]+\d+", n) and len(n) == 3)
              and len(genes_called(n, gene_list)) == 1]
    names = [gene["symbol"]]
    if simple(typed_name) not in gene["uniprot_ids"]:
        names.append(typed_name)
    for name in others[:4] + [gene["name"]]:
        names.append(name)
    unique_names = list({simple(n): n for n in reversed(names)}.values())[::-1]
    return {"typed": typed_name, "symbol": gene["symbol"], "full_name": gene["name"],
            "hgnc_id": gene["hgnc_id"], "ensembl_id": gene["ensembl_gene_id"],
            "uniprot_id": gene["uniprot_ids"].split("|")[0], "search_names": unique_names}


# ---------- Step 2: the disease ----------

def find_disease(typed_name):
    """Get the official disease name and ID from Open Targets."""
    query = """query($q: String!) { search(queryString: $q, entityNames: ["disease"],
               page: {index: 0, size: 1}) { hits { id name } } }"""
    hits = ask(OPEN_TARGETS_URL, body={"query": query, "variables": {"q": typed_name}}).json()["data"]["search"]["hits"]
    if not hits:
        raise ValueError(f"'{typed_name}' is not a known disease. Check the spelling.")
    names = [typed_name]
    if hits[0]["name"].lower() != typed_name.lower():
        names.append(hits[0]["name"])
    return {"typed": typed_name, "official_name": hits[0]["name"], "disease_id": hits[0]["id"],
            "search_names": names}


# ---------- Step 3: search the databases ----------

def search_pubmed(target, disease, limit):
    def any_of(names):
        return "(" + " OR ".join(f'"{n}"[Title/Abstract]' for n in names) + ")"
    query = any_of(target["search_names"])
    if disease:
        query += " AND " + any_of(disease["search_names"])
    query += " AND pubmed pmc open access[filter]"
    ids = ask(f"{PUBMED_URL}/esearch.fcgi", {"db": "pubmed", "term": query, "retmax": limit,
                                           "retmode": "json", "sort": "relevance"}).json()["esearchresult"]["idlist"]
    if not ids:
        return []
    xml = ET.fromstring(ask(f"{PUBMED_URL}/efetch.fcgi",
                            {"db": "pubmed", "id": ",".join(ids), "retmode": "xml"}).content)
    papers = []
    for item in xml.findall("PubmedArticle"):
        # Only the paper's OWN IDs. The reference list further down holds IDs of other papers.
        own_ids = {i.get("IdType"): i.text for i in item.findall("PubmedData/ArticleIdList/ArticleId")}
        types = [t.text for t in item.iter("PublicationType")]
        title = item.find(".//ArticleTitle")
        papers.append({
            "pmcid": own_ids.get("pmc"), "pmid": item.findtext("MedlineCitation/PMID"), "doi": own_ids.get("doi"),
            "title": "".join(title.itertext()) if title is not None else "",
            "abstract": " ".join("".join(a.itertext()) for a in item.findall(".//Abstract/AbstractText")),
            "retracted": "Retracted Publication" in types})
    return papers


def search_europe_pmc(target, disease, limit):
    def any_of(names):
        return "(" + " OR ".join(f'"{n}"' for n in names) + ")"
    query = any_of(target["search_names"])
    if disease:
        query += " AND " + any_of(disease["search_names"])
    query += " AND OPEN_ACCESS:Y AND HAS_FT:Y"
    results = ask(EUROPE_PMC_URL, {"query": query, "format": "json", "resultType": "core",
                                   "pageSize": limit}).json()["resultList"]["result"]
    return [{"pmcid": r.get("pmcid"), "pmid": r.get("pmid"), "doi": r.get("doi"), "title": r.get("title"),
             "abstract": r.get("abstractText"),
             "retracted": "retracted publication" in str(r.get("pubTypeList")).lower()} for r in results]


def search_openalex(target, disease, limit):
    words = target["symbol"] + (" " + disease["typed"] if disease else "")
    results = ask(OPENALEX_URL, {"search": words, "per-page": limit,
                                 "filter": "is_oa:true,has_pmcid:true"}).json()["results"]
    papers = []
    for r in results:
        ids = r.get("ids") or {}
        # OpenAlex stores the abstract as {word: [positions]}, so put the words back in order.
        places = [(p, word) for word, spots in (r.get("abstract_inverted_index") or {}).items() for p in spots]
        papers.append({"pmcid": ids.get("pmcid"), "pmid": ids.get("pmid"), "doi": r.get("doi"),
                       "title": r.get("title"), "abstract": " ".join(word for _, word in sorted(places)),
                       "retracted": bool(r.get("is_retracted"))})
    return papers


def tidy(paper, source):
    """Write IDs the same way for every database, and remove web page tags from the text."""
    def number(value):
        found = re.search(r"(\d+)/?$", value or "")
        return found.group(1) if found else ""

    def plain(text):
        return " ".join(re.sub(r"</?[A-Za-z][^>]*>", " ", text or "").split())
    return {"pmcid": "PMC" + number(paper["pmcid"]) if number(paper["pmcid"]) else "",
            "pmid": number(paper["pmid"]),
            "doi": (paper["doi"] or "").lower().replace("https://doi.org/", ""),
            "title": plain(paper["title"]), "abstract": plain(paper["abstract"]),
            "retracted": paper["retracted"], "found_in": [source]}


# ---------- Step 4: keep only good papers ----------

def name_pattern(name):
    """Search pattern for a gene name. Also accepts a mutation stuck to it, such as KRASG12C."""
    letters = re.escape(name).replace(r"\-", "-").replace("-", r"[\s\-]?").replace(r"\ ", r"[\s\-]")
    return rf"(?<![A-Za-z0-9]){letters}(?=[A-Z]\d+[A-Z*]|[a-g]?(?![A-Za-z0-9]))"


def is_about(text, target, disease):
    if not any(re.search(name_pattern(n), text, re.I) for n in target["search_names"]):
        return False
    if not disease:
        return True
    names = [n.lower() for n in disease["search_names"]]
    words = [w.strip(",()") for n in names for w in n.split()]
    words = [w for w in words if len(w) > 3 and w not in GENERAL_WORDS]
    return any(w in text.lower() for w in names + words)


def choose_papers(found, target, disease):
    """Merge copies of the same paper, then drop the ones we cannot use. Every drop has a reason."""
    papers, removed, seen = [], [], {}
    for paper in found:
        title = re.sub(r"[^a-z0-9]", "", paper["title"].lower())
        copy = seen.get(paper["pmcid"]) or seen.get(title)
        if copy:
            copy["found_in"] = sorted(set(copy["found_in"] + paper["found_in"]))
            copy["retracted"] = copy["retracted"] or paper["retracted"]
            copy["abstract"] = copy["abstract"] or paper["abstract"]
            continue
        if not paper["pmcid"]:
            removed.append({"title": paper["title"], "reason": "no PMCID, so no free full text"})
            continue
        seen[paper["pmcid"]] = paper
        if title:
            seen[title] = paper
        papers.append(paper)

    kept = []
    for paper in papers:
        if paper["retracted"]:
            removed.append({"title": paper["title"], "reason": "retracted"})
        elif not is_about(paper["title"] + " " + paper["abstract"], target, disease):
            removed.append({"title": paper["title"], "reason": "title and abstract are not about the target"
                                                               + (" and disease" if disease else "")})
        else:
            kept.append({k: v for k, v in paper.items() if k not in ("retracted", "abstract")})
    return kept, removed


# ---------- Run Layer 1 ----------

def run_layer1(target_name, disease_name, limit, gene_list, output_file):
    target = find_target(target_name, gene_list)
    print(f"   Target : {target_name} -> gene {target['symbol']}, protein {target['uniprot_id']} ({target['full_name']})")
    disease = find_disease(disease_name) if disease_name else None
    if disease:
        print(f"   Disease: {disease_name} -> {disease['official_name']} ({disease['disease_id']})")
    else:
        print("   Disease: none given, so papers on any topic about the target are used")

    found, failed = [], []
    for source, search in [("PubMed", search_pubmed), ("Europe PMC", search_europe_pmc), ("OpenAlex", search_openalex)]:
        try:
            papers = search(target, disease, limit)
            found += [tidy(p, source) for p in papers]
            print(f"   {source}: {len(papers)} papers")
        except (requests.RequestException, ET.ParseError, KeyError, ValueError) as error:
            failed.append(source)
            print(f"   {source}: NOT WORKING right now, skipped ({str(error)[:80]})")
    if len(failed) == 3:
        raise ValueError("None of the paper databases answered. Check your internet and try again later.")

    papers, removed = choose_papers(found, target, disease)
    print(f"   Kept {len(papers)} different papers, removed {len(removed)}")
    result = {"searched_on": str(date.today()), "target": target, "disease": disease,
              "databases_that_failed": failed, "papers": papers, "removed_papers": removed}
    output_file.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return result
