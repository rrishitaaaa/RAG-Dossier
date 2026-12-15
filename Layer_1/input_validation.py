import re

SUPPORTED_ORGANISMS = {
    "homo sapiens": ("Homo sapiens", "9606"),
    "human": ("Homo sapiens", "9606"),
    "mus musculus": ("Mus musculus", "10090"),
    "mouse": ("Mus musculus", "10090"),
}


def validate_input(user_input: dict) -> dict:
    """Validates non-empty target/disease strings and normalizes organism."""
    target = user_input.get("raw_target", "")
    disease = user_input.get("raw_disease", "")
    organism_key = user_input.get("raw_organism", "Homo sapiens").lower()

    if not target or len(target) < 2 or not re.match(r"^[A-Za-z0-9_\-\s]+$", target):
        raise ValueError(f"Invalid target input: '{target}'")

    if not disease or len(disease) < 3:
        raise ValueError(f"Invalid disease input: '{disease}'")

    if organism_key not in SUPPORTED_ORGANISMS:
        raise ValueError(
            f"Unsupported organism: '{organism_key}'. "
            f"Supported: {sorted(set(v[0] for v in SUPPORTED_ORGANISMS.values()))}"
        )

    org_name, taxon_id = SUPPORTED_ORGANISMS[organism_key]
    return {
        "target": target,
        "disease": disease,
        "organism": org_name,
        "taxon_id": taxon_id,
    }