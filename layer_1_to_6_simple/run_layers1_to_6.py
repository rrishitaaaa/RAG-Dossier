"""Runs Layers 1 to 6, one after another.

In PyCharm: open this file and press Run. It asks for the target and the disease.
In the terminal:
    python run_layers1_to_6.py SHANK3 autism             gene or protein + disease
    python run_layers1_to_6.py SHANK3                    gene or protein only
    python run_layers1_to_6.py --folder path/to/run      only Layers 4 to 6, on a finished Layer 1 to 3 run

Add --papers 10 for a quicker run (the normal number is 25 from each database).
"""
import argparse
import os
import re
import sys
from datetime import datetime
from pathlib import Path

from layer1_find_papers import load_gene_list, run_layer1
from layer2_read_papers import run_layer2
from layer3_extract_information import load_ai, run_layer3
from layer4_build_knowledge_base import run_layer4
from layer5_find_evidence import run_layer5
from layer6_summarise_evidence import run_layer6

PROJECT = Path(__file__).resolve().parent
DOWNLOADS = PROJECT / "downloads"


def run_1_to_3(target, disease, papers_wanted):
    """The same steps as run_layers1_to_3.py. Returns the run folder."""
    name = re.sub(r"[^A-Za-z0-9]+", "_", f"{target} {disease}").strip("_")
    run_folder = PROJECT / "outputs" / f"{name}_{datetime.now():%Y-%m-%d_%H-%M-%S}"

    print("\nLAYER 1: finding papers")
    gene_list = load_gene_list(DOWNLOADS)
    run_folder.mkdir(parents=True)
    try:
        layer1 = run_layer1(target, disease, papers_wanted, gene_list, run_folder / "layer1_papers.json")
    except Exception:
        run_folder.rmdir()  # nothing was found, so do not leave an empty folder behind
        raise
    if not layer1["papers"]:
        raise ValueError("No open access papers were found. Try without the disease, or check the names.")

    print("\nLAYER 2: reading papers")
    papers = run_layer2(layer1["papers"], run_folder, DOWNLOADS / "papers")
    if not papers:
        raise ValueError("No paper could be read in full. The websites may be down, so try again later.")

    print("\nLAYER 3: extracting information")
    print("   Loading the AI model (the first time takes a few minutes)...")
    run_layer3(papers, layer1["target"], gene_list, run_folder, load_ai())
    return run_folder


def run_4_to_6(run_folder):
    for name in ("layer1_papers.json", "layer2_papers", "layer2_report.json", "layer3_evidence.json"):
        if not (run_folder / name).exists():
            raise FileNotFoundError(f"{name} is missing from {run_folder}")
    steps = [("LAYER 4: building the knowledge base", run_layer4, "layer4_knowledge_base.json"),
             ("LAYER 5: finding evidence", run_layer5, "layer5_evidence.json"),
             ("LAYER 6: summarising evidence", run_layer6, "layer6_summaries.json")]
    for _, _, output in steps:
        (run_folder / output).unlink(missing_ok=True)  # an old file must never look like a new result
    for title, run_layer, output in steps:
        print(f"\n{title}")
        run_layer(run_folder)
        if not (run_folder / output).exists():
            raise FileNotFoundError(f"{output} was not made")


def main():
    parser = argparse.ArgumentParser(description="Target dossier, Layers 1 to 6")
    parser.add_argument("target", nargs="?", help="a gene, a protein or a UniProt ID")
    parser.add_argument("disease", nargs="*", help="a disease (you can leave this out)")
    parser.add_argument("--papers", type=int, default=25, help="papers to ask for from each database")
    parser.add_argument("--folder", help="a finished Layer 1 to 3 run folder, to run only Layers 4 to 6")
    choice = parser.parse_args()

    if not os.environ.get("GEMINI_API_KEY"):  # check now, not after 30 minutes of work
        raise ValueError("GEMINI_API_KEY is not set. Layer 6 needs it. See the README for how to add it in PyCharm.")

    if choice.folder:
        run_folder = Path(choice.folder)
    else:
        target, disease = choice.target, " ".join(choice.disease)
        if not target:  # started with the Run button
            target = input("Gene or protein: ").strip()
            disease = input("Disease (press Enter to leave it out): ").strip()
        if not target:
            raise ValueError("A gene or protein is needed.")
        run_folder = run_1_to_3(target, disease, choice.papers)
    run_4_to_6(run_folder)
    print(f"\nDONE: {run_folder / 'layer6_summaries.json'}")


if __name__ == "__main__":
    try:
        main()
    except ImportError as error:
        sys.exit(f"\nSTOPPED: a package is missing ({error}). Run: python -m pip install -r requirements.txt")
    except Exception as error:
        sys.exit(f"\nSTOPPED: {error}")
