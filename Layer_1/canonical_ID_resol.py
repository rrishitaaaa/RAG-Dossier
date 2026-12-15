import requests

OPENTARGETS_URL = "https://api.platform.opentargets.org/graphql"
UNIPROT_SEARCH_URL = "https://rest.uniprot.org/uniprotkb/search"


def resolve_canonical_ids(normalized: dict) -> dict:
    """Resolves Ensembl, UniProt, HGNC symbol, synonyms, and MONDO/EFO/MeSH IDs."""
    # 1. Fetch Target & Disease details from Open Targets
    query = """
    query getCanonical($ensemblId: String!, $diseaseId: String!) {
      target(ensemblId: $ensemblId) {
        id
        approvedSymbol
        approvedName
        proteinIds { id source }
        synonyms { label }
      }
      disease(efoId: $diseaseId) {
        id
        name
        dbXRefs
        synonyms { terms }
      }
    }
    """
    r = requests.post(
        OPENTARGETS_URL,
        json={
            "query": query,
            "variables": {
                "ensemblId": normalized["ensembl_id"],
                "diseaseId": normalized["disease_id"],
            },
        },
        timeout=30,
    )
    r.raise_for_status()
    data = r.json().get("data", {})
    t_data = data.get("target") or {}
    d_data = data.get("disease") or {}

    # Extract UniProt ID (fallback to UniProt REST API if needed)
    uniprot_ids = [
        p["id"] for p in t_data.get("proteinIds", []) if p.get("source") == "uniprot_swissprot"
    ]
    uniprot_id = uniprot_ids[0] if uniprot_ids else None
    if not uniprot_id:
        u_resp = requests.get(
            UNIPROT_SEARCH_URL,
            params={
                "query": f"gene_exact:{t_data.get('approvedSymbol')} AND organism_id:{normalized['taxon_id']} AND reviewed:true",
                "format": "json",
                "size": 1,
            },
            timeout=20,
        )
        if u_resp.ok and u_resp.json().get("results"):
            uniprot_id = u_resp.json()["results"][0]["primaryAccession"]

    # Extract MeSH ID from disease cross-references
    mesh_ids = [x for x in d_data.get("dbXRefs", []) if x.startswith("MESH:")]

    # Collect synonyms
    target_synonyms = sorted({s["label"] for s in t_data.get("synonyms", []) if s.get("label")})[:5]
    disease_synonyms = []
    for group in d_data.get("synonyms", []) or []:
        disease_synonyms.extend(group.get("terms", []))
    disease_synonyms = sorted(set(disease_synonyms))[:5]

    return {
        **normalized,
        "canonical_ids": {
            "gene_symbol": t_data.get("approvedSymbol", normalized["normalized_target_name"]),
            "approved_name": t_data.get("approvedName", ""),
            "ensembl_id": normalized["ensembl_id"],
            "uniprot_id": uniprot_id,
            "disease_ontology_id": normalized["disease_id"],  # MONDO or EFO
            "mesh_ids": mesh_ids,
        },
        "target_synonyms": target_synonyms,
        "disease_synonyms": disease_synonyms,
    }