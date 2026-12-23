# RAG Dossier: Layers 1 to 7

Give it a gene or protein. A disease is optional. It finds open access papers and database records, stores them in a
vector database, picks the best evidence for eight dossier sections, writes short claims and makes a Word dossier.
Every claim lists its source IDs.

## Set up in PyCharm (once)

1. Open the `layer_1_to_7` folder in PyCharm. Use a virtual environment with Python 3.9 or newer.
2. In PyCharm's Terminal: `python -m pip install -r requirements.txt`
3. Make a Gemini API key at https://aistudio.google.com/apikey
4. Right-click `run_layers1_to_7.py`, then Modify Run Configuration. In Environment variables, add
   `GEMINI_API_KEY=your key`. Never write the key in the code or upload it to GitHub.

The first run downloads the PubMedBERT model (about 440 MB).

### Ollama instead of Gemini

Layer 6 can use a model that runs on your Mac with Ollama. Then no Gemini key is needed.
1. Open Ollama.app. It must stay open while Layer 6 runs.
2. In the Terminal download the model once: `ollama pull llama3.2:3b`
3. At the top of `layer6_summarise_evidence.py` set `MODEL_SOURCE = "ollama"`. Set it to `"gemini"` to use Gemini again.

## Run

Press Run on `run_layers1_to_7.py`. It asks for the target and the disease. Press Enter to leave the disease out.
From a terminal: `python run_layers1_to_7.py SHANK3 autism` or `python run_layers1_to_7.py SHANK3`.

If a later layer fails you do not need to start again. Run that layer's file with the run folder as its Script parameter,
for example `layer6_summarise_evidence.py outputs/SHANK3_autism_2026-12-22_10-00-00`.
Running Layer 6 again replaces `layer6_summaries.json`. If you corrected claims by hand, copy the run folder first.

## Files

| File | What it does | Writes |
|---|---|---|
| `run_layers1_to_7.py` | Runs everything | |
| `layer1_find_papers.py` | Finds papers | `layer1_papers.json` |
| `layer2_read_papers.py` | Cuts papers into paragraphs and table rows with IDs | `layer2_papers/`, `layer2_report.json` |
| `layer3_extract_information.py` | NER finds genes. Also finds relations | `layer3_evidence.json`, `layer3_results.csv` |
| `layer4_build_knowledge_base.py` | Adds UniProt, Open Targets and ClinicalTrials.gov. Cuts everything into chunks and saves vectors in ChromaDB | `layer4_knowledge_base.json`, `vector_db/` |
| `layer5_find_evidence.py` | BM25 word search and meaning search, joined by reciprocal rank fusion. Passages where NER marked the target move up | `layer5_evidence.json` |
| `layer6_summarise_evidence.py` | Writes and checks the claims and the SWOT. Lists the clinical trials | `layer6_summaries.json` |
| `layer7_write_dossier.py` | Makes the Word dossier from the checked claims. No AI model is used here | `layer7_dossier.docx` |

## The eight sections

Overview, genetic evidence, expression, proof of concept, can it be targeted, existing drugs and trials, safety and biomarkers.

## How the checks work

- Layer 6 rejects a claim or a SWOT point if it names a source ID that does not exist or uses a number that is not in its
  sources. It asks the model once more, then drops it.
- The strength of a claim is decided by code, not by the model.
- The model does not choose the clinical trials. The code copies each trial word for word.
- Layer 7 stops if a claim names an ID that is not in the knowledge base.
- A section with no claims says why. "No evidence was found" appears only when Layer 5 found none.

## Limits

- The code checks source IDs and numbers written as digits. It cannot check that a sentence means the same as its
  source, so a person must read every claim.
- The SWOT is the model's judgement. Each point lists its claims, but an expert must review it.
- NER only gives a small boost to passages that mention the target. It never removes a passage.
- Human data counts only where Layer 3 labelled that piece as human, so some claims may be rated lower than they should.
- Free tier Gemini text may be used by Google. Never send confidential Syngene data.
- A small local model (Ollama) writes weaker claims than Gemini, so more claims may be dropped and every claim must be read.
