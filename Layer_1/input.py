import sys


def get_user_input() -> dict:
    """Collects target, disease, and organism from CLI arguments or interactive prompts."""
    if len(sys.argv) >= 3:
        target = sys.argv[1]
        disease = sys.argv[2]
        organism = sys.argv[3] if len(sys.argv) >= 4 else "Homo sapiens"
    else:
        target = input("Enter Drug Target (e.g., KRAS): ")
        disease = input("Enter Disease (e.g., non-small cell lung carcinoma): ")
        organism = input("Enter Organism [default: Homo sapiens]: ") or "Homo sapiens"

    return {
        "raw_target": target.strip(),
        "raw_disease": disease.strip(),
        "raw_organism": organism.strip(),
    }