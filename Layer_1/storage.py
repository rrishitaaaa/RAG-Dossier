import json
import os
import re


def save_layer1_output(resolved: dict, queries: dict, records: list[dict], output_dir: str = "outputs") -> str:
    """Saves Layer 1 output with separate articles/datasets lists and Layer 2 PMC IDs."""
    os.makedirs(output_dir, exist_ok=True)
    gene = resolved["canonical_ids"]["gene_symbol"]
    disease_slug = re.sub(r"[^a-zA-Z0-9]+", "_", resolved["normalized_disease_name"]).strip("_").lower()[:35]
    out_path = os.path.join(output_dir, f"layer1_{gene}_{disease_slug}.json")

    articles = [r for r in records if r.get("record_type") != "dataset"]
    datasets = [r for r in records if r.get("record_type") == "dataset"]
    layer2_pmcids = list(dict.fromkeys(a["pmcid"] for a in articles if a.get("pmcid")))

    payload = {
        "layer": "Layer 1 - Literature Acquisition & Curation",
        "query_context": {
            "target": resolved["canonical_ids"],
            "disease": resolved["normalized_disease_name"],
            "organism": resolved["organism"],
            "taxon_id": resolved["taxon_id"],
            "search_queries": queries,
        },
        "summary": {
            "unique_curated_articles": len(articles),
            "unique_curated_datasets": len(datasets),
            "open_access_pmcids_for_layer2": len(layer2_pmcids),
        },
        "layer2_pmcids": layer2_pmcids,
        "articles": articles,
        "datasets": datasets,
    }

    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)

    return out_path
