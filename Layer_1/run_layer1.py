from input import get_user_input
from input_validation import validate_input
from entity_normalization import normalize_entities
from canonical_ids import resolve_canonical_ids
from query_gen import generate_search_queries
from retrieval import retrieve_all_sources
from metadata import extract_metadata
from deduplication import deduplicate_articles
from filtering import filter_relevant_articles
from provenance import attach_provenance
from storage import save_layer1_output


def main():
    print("1.1 Reading User Input...")
    raw_input = get_user_input()

    print("1.2 Validating Input...")
    validated = validate_input(raw_input)

    print("1.3 Normalizing Target & Disease Entities...")
    normalized = normalize_entities(validated)

    print("1.4 Resolving Canonical IDs (Ensembl / UniProt / MONDO / MeSH)...")
    resolved = resolve_canonical_ids(normalized)
    print(f"   -> {resolved['canonical_ids']}")

    print("1.5 Generating Multi-Source Search Queries...")
    queries = generate_search_queries(resolved)

    print("1.6 Retrieving Literature (PubMed, Europe PMC, OpenAlex, Crossref)...")
    raw_records = retrieve_all_sources(queries, max_per_source=10)

    print("1.7 Extracting Uniform Metadata...")
    extracted = extract_metadata(raw_records)

    print("1.8 Deduplicating Records (DOI / PMID / Title)...")
    unique_articles = deduplicate_articles(extracted)
    print(f"   -> {len(extracted)} raw -> {len(unique_articles)} unique")

    print("1.9 Filtering for Target & Disease Relevance...")
    relevant_articles = filter_relevant_articles(unique_articles, resolved)
    print(f"   -> {len(relevant_articles)} relevant articles kept")

    print("1.10 Attaching Source Provenance & Traceability...")
    tracked_articles = attach_provenance(relevant_articles, queries, resolved)

    print("1.11 Organizing & Storing Layer 1 Output...")
    out_file = save_layer1_output(resolved, queries, tracked_articles)
    print(f"\nLayer 1 Complete! Curated output saved to: {out_file}")


if __name__ == "__main__":
    main()
