import time
import xml.etree.ElementTree as ET
import requests

EMAIL = "your_email@example.com"


def fetch_pubmed(query: str, max_results: int = 10) -> list[dict]:
    base = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
    s = requests.get(
        f"{base}/esearch.fcgi",
        params={"db": "pubmed", "term": query, "retmax": max_results, "retmode": "json", "email": EMAIL},
        timeout=30,
    )
    s.raise_for_status()
    pmids = s.json().get("esearchresult", {}).get("idlist", [])
    if not pmids:
        return []
    time.sleep(0.4)
    f = requests.get(
        f"{base}/efetch.fcgi",
        params={"db": "pubmed", "id": ",".join(pmids), "retmode": "xml", "email": EMAIL},
        timeout=30,
    )
    f.raise_for_status()
    root = ET.fromstring(f.text)
    return [{"source": "PubMed", "raw": ET.tostring(a, encoding="unicode")} for a in root.findall(".//PubmedArticle")]


def fetch_europe_pmc(query: str, max_results: int = 10) -> list[dict]:
    r = requests.get(
        "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
        params={"query": query, "format": "json", "resultType": "core", "pageSize": max_results},
        timeout=30,
    )
    r.raise_for_status()
    results = r.json().get("resultList", {}).get("result", [])
    return [{"source": "EuropePMC", "raw": item} for item in results]


def fetch_openalex(query: str, max_results: int = 10) -> list[dict]:
    r = requests.get(
        "https://api.openalex.org/works",
        params={"search": query, "per-page": max_results, "mailto": EMAIL},
        timeout=30,
    )
    r.raise_for_status()
    results = r.json().get("results", [])
    return [{"source": "OpenAlex", "raw": item} for item in results]


def fetch_crossref(query: str, max_results: int = 10) -> list[dict]:
    r = requests.get(
        "https://api.crossref.org/works",
        params={"query": query, "rows": max_results, "mailto": EMAIL},
        timeout=30,
    )
    r.raise_for_status()
    items = r.json().get("message", {}).get("items", [])
    return [{"source": "Crossref", "raw": item} for item in items]


def fetch_nlm_dataset_catalog(query: str, max_results: int = 10) -> list[dict]:
    """Queries the NLM Dataset Catalog Public API v1 via POST (supports Boolean + MeSH expansion)."""
    payload = {
        "q": query,
        "page": 1,
        "size": min(max_results, 50),
        "sort": "relevancy",
        "exclude_future": True,
    }
    r = requests.post(
        "https://datasetcatalog.nlm.nih.gov/public/api/v1",
        json=payload,
        headers={"Accept": "application/json", "Content-Type": "application/json"},
        timeout=30,
    )
    r.raise_for_status()
    data = r.json()
    items = (
        data.get("results")
        or data.get("datasets")
        or data.get("items")
        or data.get("data")
        or []
    )
    return [{"source": "NLMDatasetCatalog", "raw": item} for item in items]


def retrieve_all_sources(queries: dict, max_per_source: int = 10) -> list[dict]:
    """Fetches raw records from PubMed, Europe PMC, OpenAlex, Crossref, and NLM Dataset Catalog."""
    all_raw = []
    sources = [
        ("PubMed", fetch_pubmed, queries["pubmed_query"]),
        ("EuropePMC", fetch_europe_pmc, queries["europe_pmc_query"]),
        ("OpenAlex", fetch_openalex, queries["openalex_query"]),
        ("Crossref", fetch_crossref, queries["crossref_query"]),
        ("NLMDatasetCatalog", fetch_nlm_dataset_catalog, queries["nlm_dataset_query"]),
    ]
    for name, fn, q in sources:
        try:
            records = fn(q, max_results=max_per_source)
            print(f"   -> {name}: retrieved {len(records)} raw records")
            all_raw.extend(records)
        except Exception as e:
            print(f"   -> {name}: skipped due to error ({e})")
    return all_raw
