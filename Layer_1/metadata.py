import re
import xml.etree.ElementTree as ET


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
        "source": "PubMed",
        "doi": doi.lower(),
        "pmid": pmid,
        "title": title,
        "authors": authors,
        "abstract": abstract,
        "journal": journal,
        "date": date,
    }


def _parse_europe_pmc(item: dict) -> dict:
    authors = [a.get("fullName", "") for a in (item.get("authorList") or {}).get("author", []) if a.get("fullName")]
    return {
        "source": "EuropePMC",
        "doi": (item.get("doi") or "").lower(),
        "pmid": str(item.get("pmid") or ""),
        "title": item.get("title") or "",
        "authors": authors,
        "abstract": item.get("abstractText") or "",
        "journal": item.get("journalTitle") or "",
        "date": str(item.get("pubYear") or ""),
    }


def _parse_openalex(item: dict) -> dict:
    doi = (item.get("doi") or "").replace("https://doi.org/", "").lower()
    pmid = ((item.get("ids") or {}).get("pmid") or "").split("/")[-1]
    authors = [
        (a.get("author") or {}).get("display_name", "")
        for a in item.get("authorships", [])
        if (a.get("author") or {}).get("display_name")
    ]
    journal = ((item.get("primary_location") or {}).get("source") or {}).get("display_name", "")
    return {
        "source": "OpenAlex",
        "doi": doi,
        "pmid": pmid,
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
        "source": "Crossref",
        "doi": (item.get("DOI") or "").lower(),
        "pmid": "",
        "title": (item.get("title") or [""])[0],
        "authors": authors,
        "abstract": abstract,
        "journal": (item.get("container-title") or [""])[0],
        "date": year,
    }


def extract_metadata(raw_records: list[dict]) -> list[dict]:
    """Standardizes raw records from all 4 APIs into a uniform metadata schema."""
    parsers = {
        "PubMed": _parse_pubmed,
        "EuropePMC": _parse_europe_pmc,
        "OpenAlex": _parse_openalex,
        "Crossref": _parse_crossref,
    }
    extracted = []
    for rec in raw_records:
        parser = parsers.get(rec["source"])
        if parser:
            extracted.append(parser(rec["raw"]))
    return extracted