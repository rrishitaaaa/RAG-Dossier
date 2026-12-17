"""Runs Layer 1, Layer 2 and Layer 3, one after another.

    python run_layers1_to_3.py SHANK3 autism            gene + disease
    python run_layers1_to_3.py PSD-95 autism            protein + disease
    python run_layers1_to_3.py SHANK3                   gene or protein only
    python run_layers1_to_3.py "neuroligin 3" autism    names with a space need quotes

Add --papers 10 for a quicker run (the normal number is 25 from each database).
"""
import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

from layer1_find_papers import load_gene_list, run_layer1
from layer2_read_papers import run_layer2
from layer3_extract_information import load_ai, run_layer3

PROJECT = Path(__file__).resolve().parent
DOWNLOADS = PROJECT / "downloads"


def main():
    parser = argparse.ArgumentParser(description="Target dossier, Layers 1 to 3")
    parser.add_argument("target", help="a gene, a protein or a UniProt ID")
    parser.add_argument("disease", nargs="*", help="a disease (you can leave this out)")
    parser.add_argument("--papers", type=int, default=25, help="papers to ask for from each database")
    choice = parser.parse_args()
    disease = " ".join(choice.disease)

    name = re.sub(r"[^A-Za-z0-9]+", "_", f"{choice.target} {disease}").strip("_")
    output = PROJECT / "outputs" / f"{name}_{datetime.now():%Y-%m-%d_%H-%M-%S}"

    print("\nLAYER 1: finding papers")
    gene_list = load_gene_list(DOWNLOADS)
    output.mkdir(parents=True)
    try:
        layer1 = run_layer1(choice.target, disease, choice.papers, gene_list, output / "layer1_papers.json")
    except Exception:
        output.rmdir()  # nothing was found, so do not leave an empty folder behind
        raise
    if not layer1["papers"]:
        raise ValueError("No open access papers were found. Try without the disease, or check the names.")

    print("\nLAYER 2: reading papers")
    papers = run_layer2(layer1["papers"], output, DOWNLOADS / "papers")
    if not papers:
        raise ValueError("No paper could be read in full. The websites may be down, so try again later.")

    print("\nLAYER 3: extracting information")
    print("   Loading the AI model (the first time takes a few minutes)...")
    results, genes = run_layer3(papers, layer1["target"], gene_list, output, load_ai())

    about = sum(r["about_target"] for r in results)
    print(f"\nDONE: {len(papers)} papers, {len(genes)} different genes, {len(results)} results "
          f"({about} about {layer1['target']['symbol']})")
    print(f"Open this in Excel: {output / 'layer3_results.csv'}")


if __name__ == "__main__":
    try:
        main()
    except ImportError as error:
        sys.exit(f"\nSTOPPED: a package is missing ({error}). Run: python -m pip install -r requirements.txt")
    except Exception as error:
        sys.exit(f"\nSTOPPED: {error}")
