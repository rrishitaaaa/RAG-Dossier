def generate_search_queries(resolved: dict) -> dict:
    """Builds Boolean queries using canonical names, synonyms, and research scope terms."""
    gene = resolved["canonical_ids"]["gene_symbol"]
    disease = resolved["normalized_disease_name"]

    target_terms = [gene] + [s for s in resolved.get("target_synonyms", [])[:2] if len(s) >= 3]
    disease_terms = [disease] + resolved.get("disease_synonyms", [])[:1]

    target_bool = " OR ".join(f'"{t}"' for t in target_terms)
    disease_bool = " OR ".join(f'"{d}"' for d in disease_terms)

    pubmed_query = (
        f'({target_bool})[Title/Abstract] AND ({disease_bool})[Title/Abstract] '
        f'AND (inhibitor OR "drug target" OR "clinical trial" OR safety OR resistance)'
    )
    general_query = f'({target_bool}) AND ({disease_bool})'
    simple_query = f"{gene} {disease}"

    return {
        "pubmed_query": pubmed_query,
        "europe_pmc_query": general_query,
        "openalex_query": simple_query,
        "crossref_query": simple_query,
    }