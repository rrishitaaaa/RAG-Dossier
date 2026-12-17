import re
import xml.etree.ElementTree as ET


def _norm_pmcid(val: str) -> str:
    val = (val or "").strip().upper()
    if not val:
        return ""
    m = re.search(r"PMC\d+", val)
    if m:
        return m.group(0)
    if val.isdigit():
        return f"PMC{val}"
    return ""


def _reconstruct_openalex_abstract(inv_index: dict | None) -> str:
    if not inv_index:
        return ""
    words = {}
    for word, positions in inv_index.items():
        for pos in positions:
            words[pos] = word
    return " ".join(words[i] for i in sorted(words))


def _parse_pubmed(xml_str: str) -> dict:
    a = ET.fromstring(xml_str)
    pmid = a.findtext(".//MedlineCitation/PMID", default="").strip()
    doi = next(
        (el.text.strip() for el in a.findall(".//ArticleId") if el.attrib.get("IdType") == "doi" and el.text),
        "",
    )
    pmcid = next(
        (el.text.strip() for el in a.findall(".//ArticleId") if el.attrib.get("IdType") == "pmc" and el.text),
        "",
    )
    title_el = a.find(".//ArticleTitle")
    title = "".join(title_el.itertext()).strip() if title_el is not None else ""
    authors = [
        f"{au.findtext('LastName', '')} {au.findtext('Initials', '')}".strip()
        for au in a.findall(".//AuthorList/Author")
        if au.findtext("LastName")
    ]
    abstract = " ".join("".join(ab.itertext()).strip() for ab in a.findall(".//Abstract/AbstractText"))
    journal = a.findtext(".//Journal/Title", default="").strip()
    date = a.findtext(".//Journal/JournalIssue/PubDate/Year", default="").strip()
    return {
        "record_type": "article",
        "source": "PubMed",
        "doi": doi.lower(),
        "pmid": pmid,
        "pmcid": _norm_pmcid(pmcid),
        "title": title,
        "authors": authors,
        "abstract": abstract,
        "journal": journal,
        "date": date,
    }


def _parse_europe_pmc(item: dict) -> dict:
    authors = [a.get("fullName", "") for a in (item.get("authorList") or {}).get("author", []) if a.get("fullName")]
    return {
        "record_type": "article",
        "source": "EuropePMC",
        "doi": (item.get("doi") or "").lower(),
        "pmid": str(item.get("pmid") or ""),
        "pmcid": _norm_pmcid(str(item.get("pmcid") or "")),
        "title": item.get("title") or "",
        "authors": authors,
        "abstract": item.get("abstractText") or "",
        "journal": item.get("journalTitle") or "",
        "date": str(item.get("pubYear") or ""),
    }


def _parse_openalex(item: dict) -> dict:
    ids = item.get("ids") or {}
    doi = (item.get("doi") or "").replace("https://doi.org/", "").lower()
    pmid = (ids.get("pmid") or "").split("/")[-1]
    pmcid = _norm_pmcid(ids.get("pmcid") or "")
    authors = [
        (a.get("author") or {}).get("display_name", "")
        for a in item.get("authorships", [])
        if (a.get("author") or {}).get("display_name")
    ]
    journal = ((item.get("primary_location") or {}).get("source") or {}).get("display_name", "")
    return {
        "record_type": "article",
        "source": "OpenAlex",
        "doi": doi,
        "pmid": pmid,
        "pmcid": pmcid,
        "title": item.get("title") or "",
        "authors": authors,
        "abstract": _reconstruct_openalex_abstract(item.get("abstract_inverted_index")),
        "journal": journal,
        "date": str(item.get("publication_year") or ""),
    }


def _parse_crossref(item: dict) -> dict:
    authors = [
        f"{a.get('family', '')} {a.get('given', '')}".strip()
        for a in item.get("author", [])
        if a.get("family")
    ]
    abstract = re.sub(r"<[^>]+>", "", item.get("abstract") or "").strip()
    date_parts = (item.get("issued") or {}).get("date-parts", [[""]])
    year = str(date_parts[0][0]) if date_parts and date_parts[0] else ""
    return {
        "record_type": "article",
        "source": "Crossref",
        "doi": (item.get("DOI") or "").lower(),
        "pmid": "",
        "pmcid": "",
        "title": (item.get("title") or [""])[0],
        "authors": authors,
        "abstract": abstract,
        "journal": (item.get("container-title") or [""])[0],
        "date": year,
    }


def _parse_nlm_dataset(item: dict) -> dict:
    src = item.get("source") if isinstance(item.get("source"), dict) else item

    raw_doi = src.get("doi") or src.get("identifier") or ""
    if isinstance(raw_doi, list):
        raw_doi = next((str(x) for x in raw_doi if "10." in str(x)), str(raw_doi[0]) if raw_doi else "")
    doi = re.sub(r"^https?://(dx\.)?doi\.org/", "", str(raw_doi)).strip().lower()
    if not doi.startswith("10."):
        doi = ""

    raw_authors = src.get("contributors") or src.get("authors") or []
    authors = []
    for a in raw_authors:
        if isinstance(a, str):
            authors.append(a)
        elif isinstance(a, dict):
            name = a.get("name") or a.get("full_name") or a.get("display_name") or ""
            if name:
                authors.append(name)

    repo = src.get("repository_name") or src.get("repository") or "NLM Dataset Catalog"
    if isinstance(repo, dict):
        repo = repo.get("name") or "NLM Dataset Catalog"

    issued = str(src.get("issued") or src.get("issued_date") or src.get("date") or "")
    year_match = re.search(r"\b(19|20)\d{2}\b", issued)
    year = year_match.group(0) if year_match else issued

    return {
        "record_type": "dataset",
        "source": "NLMDatasetCatalog",
        "doi": doi,
        "pmid": "",
        "pmcid": "",
        "title": src.get("title") or "",
        "authors": authors,
        "abstract": src.get("description") or src.get("description_excerpt") or "",
        "journal": str(repo),
        "date": year,
        "dataset_url": item.get("dataset_url") or src.get("homepage") or "",
        "homepage": src.get("homepage") or "",
        "keywords": src.get("keywords") or [],
    }


def extract_metadata(raw_records: list[dict]) -> list[dict]:
    parsers = {
        "PubMed": _parse_pubmed,
        "EuropePMC": _parse_europe_pmc,
        "OpenAlex": _parse_openalex,
        "Crossref": _parse_crossref,
        "NLMDatasetCatalog": _parse_nlm_dataset,
    }
    extracted = []
    for rec in raw_records:
        parser = parsers.get(rec["source"])
        if parser:
            extracted.append(parser(rec["raw"]))
    return extracted
