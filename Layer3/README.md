# SAILS Project — Layer 3: Biomedical Information Extraction

Layer 3 consumes the **per-article JSON files produced by `py_codes/layer2_process.py`** and writes a consolidated JSON evidence package for Layer 4.

## Included workflow

1. Read Layer 2 article JSON (metadata, abstract, sections/paragraphs, tables, figure captions, references).
2. Resolve the target gene using **HGNC** (approved symbol, HGNC ID, approved name, aliases and previous symbols).
3. Map the target to **UniProtKB** protein accessions and available protein/function annotations.
4. Retrieve gene/protein annotations from the **Human Protein Atlas (HPA)**, including available tissue RNA specificity/distribution and protein-class/function fields.
5. Detect target gene and protein mentions in article text and preserve source paragraph/table/figure IDs.
6. Extract candidate biological relations (e.g. activates, inhibits, interacts_with, associated_with).
7. Identify experimental-method/result passages and assign a broad evidence class.
8. Save a provenance-aware JSON package for Layer 4.

**Explicit exclusions:** no cell-line normalization and no chemical normalization.

## Project layout

```text
Layer_3/
  layer3_pipeline.py
  requirements.txt
  README.md
  run_layer3.sh
  run_layer3.bat
  examples/
    sample_layer2_article.json
  outputs/
```

## Setup

Python 3.9+ recommended.

```bash
cd Layer_3
python -m venv .venv
# Linux/macOS
source .venv/bin/activate
# Windows PowerShell: .venv\\Scripts\\Activate.ps1
pip install -r requirements.txt
```

## Run

Point `--input` to the **Layer 2 `processed/` directory** or a single Layer 2 JSON file.

```bash
python layer3_pipeline.py --input ../processed --gene BRCA1
```

For a single file:

```bash
python layer3_pipeline.py --input ../processed/PMC1234567.json --gene BRCA1
```

Output is written to `outputs/layer3_BRCA1.json` by default.

Optional arguments:

```bash
python layer3_pipeline.py --input ../processed --gene KRAS --organism-id 9606 --output outputs
```

Use the NCBI taxonomy ID for the organism (9606 = human; 10090 = mouse). HGNC is human nomenclature, so HGNC resolution is primarily meaningful for human genes. HPA is a human resource.

## Layer 2 input contract

Each input file is one JSON object with fields similar to:

- `pmcid`, `pmid`, `doi`, `title`, `journal`, `year`
- `abstract`
- `sections`: list of sections, each with `heading`, `section_type`, and `paragraphs`
- each paragraph has `paragraph_id` and `text`
- `tables`: optional list containing `table_id`, `caption`, and `rows`
- `figures`: optional list containing `figure_id` and `caption`

This matches the output shape created by the supplied `py_codes/layer2_process.py`.

## Output contract for Layer 4

Top-level keys:

- `target_context`: HGNC resolution, UniProt matches, HPA annotations, target aliases
- `articles`: per-article `entity_mentions`, `relation_candidates`, and `experimental_evidence`
- `summary`: processing counts and errors
- `workflow`: modules, exclusions and review note

Every extracted item retains its originating Layer 2 `source_id` (paragraph ID, table ID, figure ID, or abstract ID). Layer 4 can use this ID to retrieve the full source text and Layer 7 can cite the original article/paragraph.

## Important scientific limitations

- HGNC, UniProt and HPA are live external services; network access is required for annotation lookup. If one service is unavailable, the run records its status/error and continues.
- Gene mention matching is exact against the input symbol and HGNC aliases. This avoids broad uppercase-token false positives but may miss unlisted synonyms.
- Relation extraction is pattern-based and returns **candidates with surrounding text**, not validated subject–predicate–object facts.
- Experimental evidence extraction is heuristic. It labels candidate passages and retains the source text for expert verification.
- It does not infer causality, evidence strength, or clinical actionability. Human review is required before Layer 4 treats a candidate as an asserted fact.
- HPA fields depend on the current HPA download schema and available annotations. Missing fields are not evidence of absent expression.
- This implementation intentionally does not normalize cell lines or chemicals.

## API references

- HGNC REST API: https://www.genenames.org/help/rest/
- UniProt REST API: https://www.uniprot.org/api-documentation/
- Human Protein Atlas programmatic data access: https://www.proteinatlas.org/about/help/dataaccess

## Optional biomedical NER

The core pipeline runs with exact HGNC alias matching and protein-name matching. For broader biomedical NER, install spaCy and the BioNLP13CG scispaCy model compatible with your spaCy version:

```bash
pip install spacy scispacy
# Install the matching en_ner_bionlp13cg_md model wheel from the scispaCy model release page.
```

Then run with the model available:

```bash
python layer3_pipeline.py --input ../processed --gene BRCA1 --ner-model en_ner_bionlp13cg_md
```

To disable model loading and use only target-focused matching:

```bash
python layer3_pipeline.py --input ../processed --gene BRCA1 --ner-model none
```

The model NER adds gene/protein-like mention candidates only; it does not perform cell or chemical normalization.
