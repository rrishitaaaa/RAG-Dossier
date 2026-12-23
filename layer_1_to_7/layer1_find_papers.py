"""Layer 1: find open access papers about a gene or protein, and a disease if one is given.

The result is saved in layer1_papers.json.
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

NAME_COLUMNS = ["symbol", "uniprot_ids", "name", "alias_symbol", "prev_symbol", "alias_name", "prev_name"]

# Groups of columns in the order we trust them. The official symbol comes first.
SEARCH_ORDER = [["symbol"], ["uniprot_ids"], ["name"], ["alias_symbol", "prev_symbol"], ["alias_name", "prev_name"]]

# These words are too general to show that a paper is about our disease.
GENERAL_WORDS = ["disorder", "disease", "syndrome", "spectrum", "type", "cell", "small", "non-small",
                 "large", "acute", "chronic", "familial", "primary", "cancer", "carcinoma", "tumor",
                 "tumour", "neoplasm", "early", "late", "onset", "with", "related", "associated"]


def ask(url, params=None, body=None):
    """Send a request to a website. Try 3 times before giving up."""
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


# Target

def simple(name):
    """PSD-95, psd 95 and PSD95 all become PSD95."""
    if not name:
        return ""
    return re.sub(r"[\s\-]+", "", name).upper()


def load_gene_list(folder):
    """Download the HGNC gene list once, then read it from the computer."""
    file = Path(folder) / "hgnc_gene_list.txt"
    if not file.exists():
        print("   Downloading the official gene list (first time only)...")
        content = ask(GENE_LIST_URL).content
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(content)

    gene_list = {}
    for column in NAME_COLUMNS:
        gene_list[column] = {}

    csv.field_size_limit(10000000)
    with open(file, encoding="utf-8", newline="") as handle:
        for gene in csv.DictReader(handle, delimiter="\t"):
            for column in NAME_COLUMNS:
                names = set()
                for name in (gene[column] or "").split("|"):
                    names.add(simple(name))
                for name in names:
                    if name:
                        if name not in gene_list[column]:
                            gene_list[column][name] = []
                        gene_list[column][name].append(gene)
    return gene_list


def genes_called(name, gene_list):
    """Return every gene that has this name."""
    name = simple(name)
    for columns in SEARCH_ORDER:
        found = {}
        for column in columns:
            for gene in gene_list[column].get(name, []):
                found[gene["hgnc_id"]] = gene
        if found:
            return list(found.values())
    return []


def is_safe_name(name, gene_list):
    """Very short names, and names shared by several genes, would find the wrong papers."""
    short_with_number = len(name) == 3 and re.fullmatch(r"[A-Za-z]+\d+", name)
    if len(name) < 4 and not short_with_number:
        return False
    return len(genes_called(name, gene_list)) == 1


def find_target(typed_name, gene_list):
    """Turn a gene name, protein name or UniProt ID into one official gene."""
    typed_name = re.sub(r"\s+(gene|protein)$", "", typed_name.strip(), flags=re.I)
    genes = genes_called(typed_name, gene_list)
    if not genes:
        raise ValueError(f"'{typed_name}' is not a known human gene or protein. Check the spelling. "
                         "A disease cannot be used on its own.")
    if len(genes) > 1:
        options = ", ".join([f"{g['symbol']} ({g['name']})" for g in genes])
        raise ValueError(f"'{typed_name}' can mean more than one gene. Run again with one of these: {options}")
    gene = genes[0]

    names = [gene["symbol"]]
    if simple(typed_name) not in gene["uniprot_ids"]:
        names.append(typed_name)
    other_names = []
    for name in gene["alias_symbol"].split("|") + gene["prev_symbol"].split("|"):
        if is_safe_name(name, gene_list):
            other_names.append(name)
    names = names + other_names[:4] + [gene["name"]]

    search_names = []
    already_added = []
    for name in names:
        if simple(name) not in already_added:
            already_added.append(simple(name))
            search_names.append(name)

    return {"typed": typed_name, "symbol": gene["symbol"], "full_name": gene["name"],
            "hgnc_id": gene["hgnc_id"], "ensembl_id": gene["ensembl_gene_id"],
            "uniprot_id": gene["uniprot_ids"].split("|")[0], "search_names": search_names}


# Disease

def find_disease(typed_name):
    """Get the official disease name and ID from Open Targets."""
    query = """query($q: String!) { search(queryString: $q, entityNames: ["disease"],
               page: {index: 0, size: 1}) { hits { id name } } }"""
    reply = ask(OPEN_TARGETS_URL, body={"query": query, "variables": {"q": typed_name}}).json()
    hits = reply["data"]["search"]["hits"]
    if not hits:
        raise ValueError(f"'{typed_name}' is not a known disease. Check the spelling.")
    official_name = hits[0]["name"]
    names = [typed_name]
    if official_name.lower() != typed_name.lower():
        names.append(official_name)
    return {"typed": typed_name, "official_name": official_name, "disease_id": hits[0]["id"],
            "search_names": names}


# Paper databases

def join_names(names, field=""):
    """["SHANK3", "PSAP2"] becomes ("SHANK3" OR "PSAP2")."""
    quoted = [f'"{name}"{field}' for name in names]
    return "(" + " OR ".join(quoted) + ")"


def search_pubmed(target, disease, limit):
    field = "[Title/Abstract]"
    query = join_names(target["search_names"], field)
    if disease:
        query += " AND " + join_names(disease["search_names"], field)
    query += " AND pubmed pmc open access[filter]"

    reply = ask(f"{PUBMED_URL}/esearch.fcgi", {"db": "pubmed", "term": query, "retmax": limit,
                                              "retmode": "json", "sort": "relevance"}).json()
    ids = reply["esearchresult"]["idlist"]
    if not ids:
        return []

    reply = ask(f"{PUBMED_URL}/efetch.fcgi", {"db": "pubmed", "id": ",".join(ids), "retmode": "xml"})
    papers = []
    for item in ET.fromstring(reply.content).findall("PubmedArticle"):
        # This path gives the paper's own IDs. The reference list holds IDs of other papers.
        own_ids = {}
        for article_id in item.findall("PubmedData/ArticleIdList/ArticleId"):
            own_ids[article_id.get("IdType")] = article_id.text

        title = item.find(".//ArticleTitle")
        title_text = ""
        if title is not None:
            title_text = "".join(title.itertext())

        abstract_parts = []
        for part in item.findall(".//Abstract/AbstractText"):
            abstract_parts.append("".join(part.itertext()))
        types = [t.text for t in item.iter("PublicationType")]

        papers.append({"pmcid": own_ids.get("pmc"), "pmid": item.findtext("MedlineCitation/PMID"),
                       "doi": own_ids.get("doi"), "title": title_text, "abstract": " ".join(abstract_parts),
                       "retracted": "Retracted Publication" in types})
    return papers


def search_europe_pmc(target, disease, limit):
    query = join_names(target["search_names"])
    if disease:
        query += " AND " + join_names(disease["search_names"])
    query += " AND OPEN_ACCESS:Y AND HAS_FT:Y"
    reply = ask(EUROPE_PMC_URL, {"query": query, "format": "json", "resultType": "core", "pageSize": limit}).json()

    papers = []
    for result in reply["resultList"]["result"]:
        types = str(result.get("pubTypeList")).lower()
        papers.append({"pmcid": result.get("pmcid"), "pmid": result.get("pmid"), "doi": result.get("doi"),
                       "title": result.get("title"), "abstract": result.get("abstractText"),
                       "retracted": "retracted publication" in types})
    return papers


def rebuild_abstract(word_positions):
    """OpenAlex stores an abstract as {word: [positions]}. Put the words back in order."""
    places = []
    for word, positions in (word_positions or {}).items():
        for position in positions:
            places.append((position, word))
    places.sort()
    return " ".join([word for position, word in places])


def search_openalex(target, disease, limit):
    words = target["symbol"]
    if disease:
        words += " " + disease["typed"]
    reply = ask(OPENALEX_URL, {"search": words, "per-page": limit, "filter": "is_oa:true,has_pmcid:true"}).json()

    papers = []
    for result in reply["results"]:
        ids = result.get("ids") or {}
        papers.append({"pmcid": ids.get("pmcid"), "pmid": ids.get("pmid"), "doi": result.get("doi"),
                       "title": result.get("title"),
                       "abstract": rebuild_abstract(result.get("abstract_inverted_index")),
                       "retracted": bool(result.get("is_retracted"))})
    return papers


# Cleaning

def id_number(value):
    """Return the number at the end of an ID or a link."""
    found = re.search(r"(\d+)/?$", value or "")
    if found:
        return found.group(1)
    return ""


def plain_text(text):
    """Remove web page tags such as <i> and extra spaces."""
    text = re.sub(r"</?[A-Za-z][^>]*>", " ", text or "")
    return " ".join(text.split())


def tidy(paper, source):
    """Write the IDs and the text in the same way for every database."""
    pmcid = id_number(paper["pmcid"])
    if pmcid:
        pmcid = "PMC" + pmcid
    return {"pmcid": pmcid, "pmid": id_number(paper["pmid"]),
            "doi": (paper["doi"] or "").lower().replace("https://doi.org/", ""),
            "title": plain_text(paper["title"]), "abstract": plain_text(paper["abstract"]),
            "retracted": paper["retracted"], "found_in": [source]}


def name_pattern(name):
    """Search pattern for a gene name. It also accepts a mutation joined to the name, such as KRASG12C."""
    letters = re.escape(name).replace(r"\-", "-")
    letters = letters.replace("-", r"[\s\-]?")
    letters = letters.replace(r"\ ", r"[\s\-]")
    nothing_before = r"(?<![A-Za-z0-9])"
    mutation_or_end = r"(?=[A-Z]\d+[A-Z*]|[a-g]?(?![A-Za-z0-9]))"
    return nothing_before + letters + mutation_or_end


def mentions_target(text, target):
    for name in target["search_names"]:
        if re.search(name_pattern(name), text, re.I):
            return True
    return False


def mentions_disease(text, disease):
    text = text.lower()
    for name in disease["search_names"]:
        if name.lower() in text:
            return True
        for word in name.lower().split():
            word = word.strip(",()")
            if len(word) > 3 and word not in GENERAL_WORDS and word in text:
                return True
    return False


def merge_copies(found):
    """The same paper can come from several databases. Keep it once."""
    papers = []
    removed = []
    seen = {}
    for paper in found:
        title = re.sub(r"[^a-z0-9]", "", paper["title"].lower())
        copy = seen.get(paper["pmcid"]) or seen.get(title)
        if copy:
            copy["found_in"] = sorted(set(copy["found_in"] + paper["found_in"]))
            copy["retracted"] = copy["retracted"] or paper["retracted"]
            copy["abstract"] = copy["abstract"] or paper["abstract"]
        elif not paper["pmcid"]:
            removed.append({"title": paper["title"], "reason": "no PMCID, so no free full text"})
        else:
            papers.append(paper)
            seen[paper["pmcid"]] = paper
            if title:
                seen[title] = paper
    return papers, removed


def choose_papers(found, target, disease):
    """Drop the papers that cannot be used and write down the reason."""
    papers, removed = merge_copies(found)
    kept = []
    for paper in papers:
        text = paper["title"] + " " + paper["abstract"]
        if paper["retracted"]:
            removed.append({"title": paper["title"], "reason": "retracted"})
        elif disease and not (mentions_target(text, target) and mentions_disease(text, disease)):
            removed.append({"title": paper["title"],
                            "reason": "title and abstract are not about the target and disease"})
        elif not mentions_target(text, target):
            removed.append({"title": paper["title"], "reason": "title and abstract are not about the target"})
        else:
            kept.append({"pmcid": paper["pmcid"], "pmid": paper["pmid"], "doi": paper["doi"],
                         "title": paper["title"], "found_in": paper["found_in"]})
    return kept, removed


def run_layer1(target_name, disease_name, limit, gene_list, output_file):
    target = find_target(target_name, gene_list)
    print(f"   Target : {target_name} -> gene {target['symbol']}, protein {target['uniprot_id']} ({target['full_name']})")
    disease = None
    if disease_name:
        disease = find_disease(disease_name)
        print(f"   Disease: {disease_name} -> {disease['official_name']} ({disease['disease_id']})")
    else:
        print("   Disease: none given, so papers on any topic about the target are used")

    databases = {"PubMed": search_pubmed, "Europe PMC": search_europe_pmc, "OpenAlex": search_openalex}
    found = []
    failed = []
    for source, search in databases.items():
        try:
            papers = search(target, disease, limit)
            for paper in papers:
                found.append(tidy(paper, source))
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
