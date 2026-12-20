# RAG Dossier: Layers 1 to 6

Give it a gene or protein, and a disease if you want. It finds open access papers and database records, picks
the best evidence for seven dossier sections and writes short claims. Every claim lists its source IDs.

## Set up in PyCharm (once)

1. Open the `layer_1_to_6_simple` folder in PyCharm. If it asks, create a virtual environment (Python 3.9 or newer).
2. In PyCharm's Terminal: `python -m pip install -r requirements.txt`
3. Make a Gemini API key at https://aistudio.google.com/apikey
4. Right-click `run_layers1_to_6.py`, then Modify Run Configuration. In Environment variables, add
   `GEMINI_API_KEY=your key`. Never write the key in the code or upload it to GitHub.

## Run

Press Run on `run_layers1_to_6.py`. It asks for the target and the disease.

To use a Layer 1 to 3 run that you already have, put this in Script parameters of the same Run Configuration
(keep the quotes):

```
--folder "path/to/run_folder"
```

If only Layer 6 failed, for example because the Gemini limit was used up, run `layer6_summarise_evidence.py`
with the run folder as its Script parameter. It needs the same GEMINI_API_KEY setting.

Gemini is sometimes busy, so Layer 6 tries each request up to 8 times before it stops.

Running Layer 6 again replaces `layer6_summaries.json`. If you corrected any claims by hand, copy the run folder first.

## Files

| File | What it does | Writes |
|---|---|---|
| `run_layers1_to_6.py` | Runs everything | |
| `layer1_find_papers.py` | Finds papers | `layer1_papers.json` |
| `layer2_read_papers.py` | Cuts papers into paragraphs and table rows with IDs | `layer2_papers/`, `layer2_report.json` |
| `layer3_extract_information.py` | Finds genes and relations | `layer3_evidence.json`, `layer3_results.csv` |
| `layer4_build_knowledge_base.py` | Adds UniProt, Open Targets and ClinicalTrials.gov | `layer4_knowledge_base.json` |
| `layer5_find_evidence.py` | Picks the best evidence by words and by meaning | `layer5_evidence.json` |
| `layer6_summarise_evidence.py` | Writes and checks the claims, and lists the clinical trials | `layer6_summaries.json` |

## Clinical trials

Gemini does not choose the trials. The code adds one claim for each ClinicalTrials.gov record in the evidence and copies
its text word for word, so Gemini cannot skip one.

## Limits

- The code checks source IDs and numbers written as digits. It cannot check that a sentence means the same as its
  source, so a person must compare 20 claims with their evidence.
- Human data counts only where Layer 3 labelled that piece as human, so some claims may be rated lower than they should.
- `dropped_claims` lists every version that failed a check, even if a corrected version was kept.
