import re


def _normalize_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]", "", title.lower())


def deduplicate_articles(articles: list[dict]) -> list[dict]:
    unique, seen_doi, seen_pmid, seen_title = [], {}, {}, {}
    for art in articles:
        doi = art.get("doi", "").strip().lower()
        pmid = art.get("pmid", "").strip()
        pmcid = art.get("pmcid", "").strip()
        norm_title = _normalize_title(art.get("title", ""))

        existing = None
        if doi and doi in seen_doi:
            existing = seen_doi[doi]
        elif pmid and pmid in seen_pmid:
            existing = seen_pmid[pmid]
        elif norm_title and norm_title in seen_title:
            existing = seen_title[norm_title]

        if existing:
            if art["source"] not in existing["sources"]:
                existing["sources"].append(art["source"])
            if not existing.get("abstract") and art.get("abstract"):
                existing["abstract"] = art["abstract"]
            if not existing.get("pmid") and pmid:
                existing["pmid"] = pmid
            if not existing.get("pmcid") and pmcid:
                existing["pmcid"] = pmcid
            if not existing.get("doi") and doi:
                existing["doi"] = doi
        else:
            record = {**art, "sources": [art["source"]]}
            del record["source"]
            unique.append(record)
            if doi:
                seen_doi[doi] = record
            if pmid:
                seen_pmid[pmid] = record
            if norm_title:
                seen_title[norm_title] = record
    return unique
