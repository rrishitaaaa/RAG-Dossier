def filter_relevant_articles(articles: list[dict], resolved: dict) -> list[dict]:
    """Filters records for target/disease relevance using canonical names and synonyms."""
    gene = resolved["canonical_ids"]["gene_symbol"].lower()
    target_terms = [gene] + [s.lower() for s in resolved.get("target_synonyms", []) if len(s) >= 3]

    disease_words = [w.lower() for w in resolved["normalized_disease_name"].split() if len(w) > 3]
    disease_syns = [s.lower() for s in resolved.get("disease_synonyms", []) if len(s) >= 3]
    disease_terms = disease_words + disease_syns

    filtered = []
    for art in articles:
        text = f"{art.get('title', '')} {art.get('abstract', '')}".lower()
        if not text.strip():
            continue

        has_target = any(t in text for t in target_terms)
        has_disease = any(d in text for d in disease_terms) if disease_terms else True

        if art.get("record_type") == "dataset":
            if has_target or has_disease:
                filtered.append(art)
        else:
            if has_target and has_disease:
                filtered.append(art)

    return filtered
