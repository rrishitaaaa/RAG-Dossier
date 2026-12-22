"""Layer 5: find the evidence.

Reads  layer4_knowledge_base.json
Writes layer5_evidence.json

For each of the seven dossier sections it ranks the paper items twice
(BM25 word search and sentence-transformers meaning search), joins the two
rankings with reciprocal rank fusion, keeps the best 15 (max 3 per paper)
and adds the database items of that section.

    python layer5_find_evidence.py path/to/run_folder
"""
import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np
from rank_bm25 import BM25Okapi

MEANING_MODEL = "all-MiniLM-L6-v2"
RRF_K = 60
TOP_N = 15
MAX_PER_PAPER = 3
CHUNK_WORDS = 120   # the meaning model reads only the start of a long text
CHUNK_STEP = 100    # so long items are cut into overlapping pieces

# (section, question with disease, question without disease)
QUESTIONS = [
    ("overview",
     "What is {target}, what does it do and how is it linked to {disease}?",
     "What is {target} and what does it do?"),
    ("genetic_evidence",
     "Which mutations, deletions or variants in {target} are linked to {disease} in patients?",
     "Which mutations, deletions or variants in {target} are found in patients?"),
    ("expression",
     "In which tissues, brain regions and cell types is {target} expressed?",
     None),
    ("tractability",
     "Can {target} or its pathway be changed by a drug, antibody or gene therapy?",
     None),
    ("pipeline",
     "Which treatments or clinical trials target {target} or rescue the effects of losing it?",
     None),
    ("safety",
     "What harm or side effects come from losing, blocking or increasing {target}?",
     None),
    ("biomarkers",
     "Which measurable signs, such as EEG, imaging or blood markers, follow {target} "
     "changes or treatment response?",
     None),
]


def tokenize(text: str) -> List[str]:
    """Lower-case words; names like PSD-95 stay whole."""
    return re.findall(r"[a-z0-9]+(?:[-_][a-z0-9]+)*", text.lower())


def paper_of(item_id: str) -> str:
    """PMC6609509_s3_p2 -> PMC6609509"""
    return item_id.split("_")[0]


def make_question(section_index: int, target: str, disease: Optional[str]) -> str:
    _, with_disease, without_disease = QUESTIONS[section_index]
    if disease:
        return with_disease.format(target=target, disease=disease)
    template = without_disease or with_disease
    return template.format(target=target)


def split_into_chunks(text: str) -> List[str]:
    words = text.split()
    if len(words) <= CHUNK_WORDS:
        return [text]
    chunks = []
    for start in range(0, len(words), CHUNK_STEP):
        chunks.append(" ".join(words[start:start + CHUNK_WORDS]))
        if start + CHUNK_WORDS >= len(words):
            break
    return chunks


def ranks_from_scores(ids: List[str], scores) -> Dict[str, int]:
    """Best score gets rank 1. Equal scores are ordered by ID."""
    order = sorted(range(len(ids)), key=lambda i: (-round(float(scores[i]), 8), ids[i]))
    return {ids[i]: position + 1 for position, i in enumerate(order)}


def load_model():
    try:
        from sentence_transformers import SentenceTransformer
        return SentenceTransformer(MEANING_MODEL)
    except Exception as error:
        print("LAYER 5 ERROR: could not load the meaning model '%s': %s" % (MEANING_MODEL, error))
        raise


def build_meaning_index(model, paper_items):
    """Embed every chunk once. Returns (chunk vectors, item number of each chunk)."""
    chunk_texts, chunk_owner = [], []
    for number, item in enumerate(paper_items):
        for chunk in split_into_chunks(item["text"]):
            chunk_texts.append(chunk)
            chunk_owner.append(number)
    vectors = model.encode(chunk_texts, batch_size=32, convert_to_numpy=True,
                           normalize_embeddings=True, show_progress_bar=False)
    return vectors, np.array(chunk_owner)


def meaning_scores(model, question, vectors, owner, n_items):
    """Cosine similarity of the question with each item (best chunk counts)."""
    q = model.encode([question], convert_to_numpy=True, normalize_embeddings=True,
                     show_progress_bar=False)[0]
    sims = vectors @ q
    best = np.full(n_items, -1.0)
    np.maximum.at(best, owner, sims)
    return best


def pick_evidence(ids, word_rank, meaning_rank, mode):
    """Fuse the rankings, then keep TOP_N with at most MAX_PER_PAPER per paper."""
    scored = []
    for item_id in ids:
        wr, mr = word_rank[item_id], meaning_rank[item_id]
        if mode == "word":
            score = 1.0 / (RRF_K + wr)
        elif mode == "meaning":
            score = 1.0 / (RRF_K + mr)
        else:
            score = 1.0 / (RRF_K + wr) + 1.0 / (RRF_K + mr)
        scored.append((item_id, wr, mr, score))
    scored.sort(key=lambda row: (-round(row[3], 10), row[0]))

    kept, per_paper = [], {}
    for item_id, wr, mr, score in scored:
        paper = paper_of(item_id)
        if per_paper.get(paper, 0) >= MAX_PER_PAPER:
            continue
        per_paper[paper] = per_paper.get(paper, 0) + 1
        kept.append({"id": item_id, "kind": "paper", "rank": len(kept) + 1,
                     "word_rank": wr, "meaning_rank": mr, "score": round(score, 4)})
        if len(kept) == TOP_N:
            break
    return kept


def run_layer5(run_folder, mode="both"):
    """mode: 'both' (normal) or 'word' / 'meaning' for the hybrid-search comparison."""
    run_folder = Path(run_folder)
    kb_path = run_folder / "layer4_knowledge_base.json"
    if not kb_path.exists():
        raise FileNotFoundError("LAYER 5 STOPPED: %s is missing" % kb_path)
    with open(kb_path, encoding="utf-8") as f:
        kb = json.load(f)

    target = (kb.get("target") or {}).get("symbol")
    if not target:
        raise ValueError("LAYER 5 STOPPED: no target symbol in the Layer 4 file")
    disease_info = kb.get("disease")
    disease = disease_info.get("official_name") if disease_info else None

    items = kb.get("items", [])
    paper_items = sorted(
        (it for it in items
         if it.get("kind") == "paper"
         and it.get("text")
         and "method" not in (it.get("paper_section") or "").lower()),
        key=lambda it: it["id"])
    database_items = sorted((it for it in items if it.get("kind") == "database"),
                            key=lambda it: it["id"])
    ids = [it["id"] for it in paper_items]
    print("Layer 5: %d paper items searched, %d database items" % (len(ids), len(database_items)))
    if not ids:
        print("LAYER 5 WARNING: no paper items to search; only database items will be used")

    bm25 = BM25Okapi([tokenize(it["text"]) for it in paper_items]) if ids else None
    model, vectors, owner = None, None, None
    if ids and mode in ("both", "meaning"):
        model = load_model()
        vectors, owner = build_meaning_index(model, paper_items)

    sections = []
    for index, (section, _, _) in enumerate(QUESTIONS):
        question = make_question(index, target, disease)
        evidence = []
        if ids:
            query_tokens = tokenize(question)
            word_rank = ranks_from_scores(ids, bm25.get_scores(query_tokens))
            if model is not None:
                meaning_rank = ranks_from_scores(
                    ids, meaning_scores(model, question, vectors, owner, len(ids)))
            else:
                meaning_rank = {i: len(ids) for i in ids}  # not used in word mode
            if mode == "meaning":
                word_rank = {i: len(ids) for i in ids}     # not used in meaning mode
            evidence = pick_evidence(ids, word_rank, meaning_rank, mode)
        for item in database_items:
            if item.get("dossier_section") == section:
                evidence.append({"id": item["id"], "kind": "database", "rank": None,
                                 "word_rank": None, "meaning_rank": None, "score": None})
        if not evidence:
            print("LAYER 5 WARNING: no evidence found for section '%s'" % section)
        sections.append({"dossier_section": section, "question": question,
                         "evidence": evidence})

    output = {"meaning_model": MEANING_MODEL, "sections": sections}
    out_path = run_folder / "layer5_evidence.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)
    print("Layer 5 saved %s" % out_path)
    return out_path


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Give one run folder, for example: python layer5_find_evidence.py path/to/run_folder")
    run_layer5(Path(sys.argv[1]))
