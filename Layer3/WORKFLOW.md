# Layer 3 workflow and hand-off specification

## Position in the seven-layer architecture

`Layer 1 literature acquisition -> Layer 2 article processing -> Layer 3 biomedical information extraction -> Layer 4 scientific knowledge base`

Layer 3 does not download or parse PDFs. It reads the normalized article JSON already produced by the supplied `py_codes/layer2_process.py`.

## Execution flow

```text
Layer 2 processed/*.json
        |
        v
[3.1 Load and validate article JSON]
        |
        v
[3.2 Build target context]
        |---- HGNC REST: approved symbol, HGNC ID, aliases, previous symbols
        |---- UniProt REST: protein accession, protein name, function
        |---- HPA data API: gene/protein metadata and tissue-expression annotations
        |
        v
[3.3 Biomedical NER + target-focused mention extraction]
        |---- Optional scispaCy/BioNLP13CG model for gene/protein mentions
        |---- HGNC alias matching for the selected target
        |---- UniProt protein-name matching
        |
        v
[3.4 Gene/protein normalization]
        |---- Gene -> HGNC ID / approved symbol
        |---- Protein -> UniProt accession(s)
        |---- HPA annotations linked to Ensembl/HGNC/UniProt where available
        |
        v
[3.5 Relation extraction]
        |---- candidate predicates: activates, inhibits, interacts_with,
        |     associated_with, required_for, induces, increases, decreases
        |---- retain surrounding text and Layer 2 source_id
        |
        v
[3.6 Experimental evidence extraction]
        |---- detect methods/models/assays and result-like sentences
        |---- broad evidence class: clinical, in-vivo, in-vitro/mechanistic,
        |     reported-results, methods-description, experimental-candidate
        |---- retain evidence passage and source_id
        |
        v
[3.7 Consolidate and export layer3_<GENE>.json]
        |
        v
Layer 4: structured records + graph triples + vector chunks
```

## Role of each external resource

| Resource | Role in Layer 3 | What is stored |
|---|---|---|
| HGNC | Human gene nomenclature authority | Approved symbol/name, HGNC ID, aliases, previous symbols, Ensembl/Entrez cross-reference when returned |
| UniProtKB | Protein identity and curated protein annotation | UniProt accession, protein name, organism, function and subcellular-location annotations when returned |
| Human Protein Atlas | Protein/gene and tissue-expression annotation | HPA gene record, Ensembl/UniProt mapping, protein class, biological process/function, disease involvement and available RNA tissue specificity/distribution fields |
| Optional scispaCy model | Biomedical named-entity recognition | Gene/protein-like mentions with offsets and model labels; no normalization of cells or chemicals |

## Layer 4 hand-off

- `target_context.hgnc`: canonical human gene record.
- `target_context.uniprot.results[]`: protein accessions and annotation.
- `target_context.hpa.records[]`: HPA annotations.
- `articles[].entity_mentions[]`: normalized target mentions and optional model NER mentions.
- `articles[].relation_candidates[]`: relation predicate, context and source ID.
- `articles[].experimental_evidence[]`: evidence class, method/model terms, extracted passages and source ID.

Use `source_id` to join every extracted item back to the original Layer 2 paragraph/table/figure. Store candidate relations and evidence passages as reviewable records; do not automatically promote them to validated biological facts.
