import re

def _clean_term(term: str) -> str:
    return re.sub(r"[\"'`]+", "", term).strip()

def generate_search_queries(resolved: dict) -> dict:
    """Builds Boolean queries using canonical names, synonyms, and research scope terms."""
    gene = _clean_term(resolved["canonical_ids"]["gene_symbol"])
    disease = _clean_term(resolved["normalized_disease_name"])

    target_syns = [_clean_term(s) for s in resolved.get("target_synonyms", [])]
    target_terms = list(dict.fromkeys([gene] + [s for s in target_syns if len(s) >= 3][:2]))

    disease_syns = [_clean_term(s) for s in resolved.get("disease_synonyms", [])]
    disease_terms = list(dict.fromkeys([disease] + [s for s in disease_syns if len(s) >= 3][:2]))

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
        "nlm_dataset_query": general_query,
    }
