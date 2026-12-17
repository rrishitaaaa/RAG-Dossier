# RAG Dossier: Layers 1 to 3

Give it a gene or protein, and a disease if you want. It finds open access papers, reads them and lists
what they say about your target. Every result points to the exact place in the paper it came from.

## Set up (once)

You need Python 3.9 or newer. These commands are for Mac. On Windows, use `.venv\Scripts\python` instead of `.venv/bin/python`.

```
git clone https://github.com/rrishitaaaa/RAG-Dossier.git
cd RAG-Dossier/layer_1_to_3
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

## Run

```
.venv/bin/python run_layers1_to_3.py SHANK3 autism
.venv/bin/python run_layers1_to_3.py PSD-95 autism
.venv/bin/python run_layers1_to_3.py SHANK3
```

The first run also downloads the official gene list and the AI model, so it takes longer.
Add `--papers 10` for a quicker run. Names with a space need quotes: `"neuroligin 3"`.

## Files

| File | What it does |
|---|---|
| `run_layers1_to_3.py` | Runs the three layers |
| `layer1_find_papers.py` | Gene or protein + disease -> list of open access papers |
| `layer2_read_papers.py` | Papers -> paragraphs and table rows, each with an ID |
| `layer3_extract_information.py` | Paragraphs and rows -> genes and relations |
| `downloads/` | Made by the first run. Saved papers and the official gene list, so nothing is downloaded twice |
| `outputs/` | Made by the first run. One folder for every run |

## Results in each output folder

| File | What is in it |
|---|---|
| `layer1_papers.json` | Papers found, and papers removed with the reason |
| `layer2_papers/` | One file per paper |
| `layer2_report.json` | Papers used, and papers skipped with the reason |
| `layer3_results.csv` | The results table. Open it in Excel |
| `layer3_evidence.json` | The same results plus every gene mention, for Layer 4 |

## Check the results

1. `SHANK3` must show protein `Q9BYB0`. `PSD-95` must show gene `DLG4`.
2. `PD-1` must ask you to choose. `autism` on its own must stop.
3. Pick 20 rows in `layer3_results.csv`, open the link and find the sentence in the paper.
4. Write yes or no in the last column. Yes answers divided by 20 is the accuracy.

## Limits

- Relations come from matching words, so some are wrong. The table says which genes and which relation word are
  in the sentence. It does not say which one acts on the other.
- "Lost or mutated gene? = yes" means the sentence talks about a lost or changed gene, so read it carefully.
- Tables of primers, antibodies, reagents and statistics are left out.
- Figures, supplementary files and papers without open access full text are not used.
- Mouse genes are shown with the human symbol.
