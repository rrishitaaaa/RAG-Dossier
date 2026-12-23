"""Runs Layers 1 to 7, one after another, and makes the Word dossier.

The input is a target (a gene or protein), with or without a disease.

In PyCharm: open this file and press Run. It asks for the target and the disease.
In the terminal:
    python run_layers1_to_7.py SHANK3 autism      target and disease
    python run_layers1_to_7.py SHANK3             target only

If a later layer fails, you do not have to start again. Run that layer's file with the run folder, for example:
    python layer6_summarise_evidence.py outputs/SHANK3_autism_2026-12-22_10-00-00
"""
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
from layer6_summarise_evidence import MODEL_SOURCE, run_layer6
from layer7_write_dossier import run_layer7

PROJECT = Path(__file__).resolve().parent
DOWNLOADS = PROJECT / "downloads"
PAPERS_WANTED = 25    # papers to ask for from each of the three paper databases


def get_input():
    """Read the target and the disease. The disease is an empty text if none is given."""
    if len(sys.argv) > 1:
        target = sys.argv[1].strip()
        disease = " ".join(sys.argv[2:]).strip()
    else:
        target = input("Target (gene or protein): ").strip()
        disease = input("Disease (press Enter to leave it out): ").strip()
    if not target:
        raise ValueError("A target is needed. The disease can be left out.")
    return target, disease


def run_all(target, disease):
    name = re.sub(r"[^A-Za-z0-9]+", "_", f"{target} {disease}").strip("_")
    run_folder = PROJECT / "outputs" / f"{name}_{datetime.now():%Y-%m-%d_%H-%M-%S}"

    print("\nLAYER 1: finding papers")
    gene_list = load_gene_list(DOWNLOADS)
    run_folder.mkdir(parents=True)
    try:
        layer1 = run_layer1(target, disease, PAPERS_WANTED, gene_list, run_folder / "layer1_papers.json")
    except Exception:
        run_folder.rmdir()    # nothing was found, so do not leave an empty folder behind
        raise
    if not layer1["papers"]:
        raise ValueError("No open access papers were found. Check the names or try without the disease.")

    print("\nLAYER 2: reading papers")
    papers = run_layer2(layer1["papers"], run_folder, DOWNLOADS / "papers")
    if not papers:
        raise ValueError("No paper could be read in full. The websites may be down, so try again later.")

    print("\nLAYER 3: extracting information")
    run_layer3(papers, layer1["target"], gene_list, run_folder, load_ai())

    print("\nLAYER 4: building the knowledge base and the vector database")
    run_layer4(run_folder)

    print("\nLAYER 5: finding evidence")
    run_layer5(run_folder)

    print("\nLAYER 6: summarising evidence")
    run_layer6(run_folder)

    print("\nLAYER 7: writing the dossier")
    return run_layer7(run_folder)


def main():
    if MODEL_SOURCE == "gemini" and not os.environ.get("GEMINI_API_KEY"):    # check now, not after a long run
        raise ValueError("GEMINI_API_KEY is not set. Layer 6 needs it. "
                         "Add it in PyCharm: Modify Run Configuration, Environment variables.")
    target, disease = get_input()
    dossier = run_all(target, disease)
    print(f"\nDONE: {dossier}")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        sys.exit(f"\nSTOPPED: {error}")
