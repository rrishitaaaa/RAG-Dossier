from datetime import datetime, timezone
import hashlib


def attach_provenance(articles: list[dict], queries: dict, resolved: dict) -> list[dict]:
    """Attaches a deterministic record_id, retrieval timestamp, and source trace to each article."""
    timestamp = datetime.now(timezone.utc).isoformat()
    tracked = []

    for art in articles:
        key = art.get("doi") or art.get("pmid") or art.get("title", "")
        record_id = hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]

        tracked.append({
            "record_id": f"ART_{record_id}",
            **art,
            "provenance": {
                "retrieved_at_utc": timestamp,
                "sources": art.get("sources", []),
                "target_ensembl_id": resolved["canonical_ids"]["ensembl_id"],
                "disease_ontology_id": resolved["canonical_ids"]["disease_ontology_id"],
                "queries_used": queries,
            },
        })

    return tracked