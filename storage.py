import json
import os
import re


def save_layer1_output(resolved: dict, queries: dict, articles: list[dict], output_dir: str = "outputs") -> str:
    """Saves curated Layer 1 output as structured JSON ready for Layer 2 (Article Processing)."""
    os.makedirs(output_dir, exist_ok=True)
    gene = resolved["canonical_ids"]["gene_symbol"]
    disease_slug = re.sub(r"[^a-zA-Z0-9]+", "_", resolved["normalized_disease_name"]).strip("_").lower()[:35]
    out_path = os.path.join(output_dir, f"layer1_{gene}_{disease_slug}.json")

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
        },
        "articles": articles,
    }

    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)

    return out_path