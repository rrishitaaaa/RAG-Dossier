def filter_relevant_articles(articles: list[dict], resolved: dict) -> list[dict]:
    """Filters articles to ensure target/disease relevance and non-empty content."""
    gene = resolved["canonical_ids"]["gene_symbol"].lower()
    disease_words = [
        w.lower() for w in resolved["normalized_disease_name"].split() if len(w) > 3
    ]

    filtered = []
    for art in articles:
        text = f"{art.get('title', '')} {art.get('abstract', '')}".lower()
        if not text.strip():
            continue

        has_target = gene in text
        has_disease = any(w in text for w in disease_words) if disease_words else True

        if has_target and has_disease:
            filtered.append(art)

    return filtered