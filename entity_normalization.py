import requests

OPENTARGETS_URL = "https://api.platform.opentargets.org/graphql"


def _ot_search(query_text: str, entity_type: str) -> dict:
    query = """
    query resolveEntity($q: String!, $entities: [String!]!) {
      search(queryString: $q, entityNames: $entities, page: { index: 0, size: 1 }) {
        hits { id name entity }
      }
    }
    """
    r = requests.post(
        OPENTARGETS_URL,
        json={"query": query, "variables": {"q": query_text, "entities": [entity_type]}},
        timeout=30,
    )
    r.raise_for_status()
    hits = r.json().get("data", {}).get("search", {}).get("hits", [])
    if not hits:
        raise ValueError(f"Could not normalize {entity_type}: '{query_text}'")
    return hits[0]


def normalize_entities(validated: dict) -> dict:
    """Maps free-text target and disease names to official Open Targets entities."""
    target_hit = _ot_search(validated["target"], "target")
    disease_hit = _ot_search(validated["disease"], "disease")

    return {
        **validated,
        "normalized_target_name": target_hit["name"],
        "ensembl_id": target_hit["id"],
        "normalized_disease_name": disease_hit["name"],
        "disease_id": disease_hit["id"],
    }