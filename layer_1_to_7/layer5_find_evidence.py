"""Layer 5: find the evidence (reads the vector database made by Layer 4).

Reads  layer1_papers.json            (target and disease names only)
       vector_db/                    (ChromaDB folder made by Layer 4, collection "knowledge_base")
Writes layer5_evidence.json

For each of the eight dossier sections it ranks the paper items twice
(BM25 word search and meaning search with the vectors already stored in the
database) and joins the two rankings with reciprocal rank fusion. Items where the
NER model of Layer 3 marked the target gene get a small bonus, so they move up.
Nothing is removed because of NER. Then it keeps the best 15 (max 3 per paper)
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

from layer4_build_knowledge_base import open_vector_db    # both layers must open ChromaDB in the same way

# Must be the SAME model Layer 4 used to make the stored vectors.
MEANING_MODEL = "NeuML/pubmedbert-base-embeddings"
COLLECTION = "knowledge_base"
RRF_K = 60
TOP_N = 15
MAX_PER_PAPER = 3
PAGE = 2000
# A paper item where NER marked the target gene gets this bonus. It can be tuned.
# 0.003 is about the gap between rank 1 and rank 15 in one list (1/61 - 1/75).
NER_BONUS = 0.003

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
    ("proof_of_concept",
     "What do knockout, knockdown or rescue experiments in mice or cells show about {target} and {disease}?",
     "What do knockout, knockdown or rescue experiments in mice or cells show about {target}?"),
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
    return (without_disease or with_disease).format(target=target)


def ranks_from_scores(ids: List[str], scores) -> Dict[str, int]:
    """Best score gets rank 1. Equal scores are ordered by ID."""
    order = sorted(range(len(ids)), key=lambda i: (-round(float(scores[i]), 8), ids[i]))
    return {ids[i]: position + 1 for position, i in enumerate(order)}


def read_target(run_folder: Path):
    path = run_folder / "layer1_papers.json"
    if not path.exists():
        raise FileNotFoundError("LAYER 5 STOPPED: %s is missing" % path)
    with open(path, encoding="utf-8") as f:
        layer1 = json.load(f)
    target = (layer1.get("target") or {}).get("symbol")
    if not target:
        raise ValueError("LAYER 5 STOPPED: no target symbol in layer1_papers.json")
    disease = (layer1.get("disease") or {}).get("official_name") if layer1.get("disease") else None
    return target, disease


def read_vector_db(run_folder: Path):
    """Returns chunk ids, texts, metadata and stored vectors, sorted by chunk id."""
    db_path = run_folder / "vector_db"
    if not db_path.exists():
        raise FileNotFoundError("LAYER 5 STOPPED: %s is missing (run Layer 4 first)" % db_path)
    try:
        collection = open_vector_db(run_folder).get_collection(COLLECTION, embedding_function=None)
    except Exception as error:
        raise RuntimeError("LAYER 5 STOPPED: collection '%s' not found in %s: %s"
                           % (COLLECTION, db_path, error))
    total = collection.count()
    if total == 0:
        raise ValueError("LAYER 5 STOPPED: the vector database is empty")
    ids, texts, metas, vectors = [], [], [], []
    for offset in range(0, total, PAGE):
        page = collection.get(limit=PAGE, offset=offset,
                              include=["documents", "metadatas", "embeddings"])
        ids.extend(page["ids"])
        texts.extend(page["documents"])
        metas.extend(page["metadatas"])
        vectors.extend(page["embeddings"])
    order = sorted(range(len(ids)), key=lambda i: ids[i])
    vectors = np.array(vectors, dtype=float)[order]
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    vectors = vectors / np.where(norms == 0, 1, norms)
    return ([ids[i] for i in order], [texts[i] for i in order],
            [metas[i] for i in order], vectors)


def load_model():
    try:
        from sentence_transformers import SentenceTransformer
        return SentenceTransformer(MEANING_MODEL)
    except Exception as error:
        print("LAYER 5 ERROR: could not load the meaning model '%s': %s" % (MEANING_MODEL, error))
        raise


def best_per_item(owner: np.ndarray, chunk_scores, n_items: int) -> np.ndarray:
    """An item scores as high as its best chunk."""
    best = np.full(n_items, -np.inf)
    np.maximum.at(best, owner, chunk_scores)
    return best


def pick_evidence(ids, word_rank, meaning_rank, mode, marked):
    """Fuse the rankings, then keep TOP_N with at most MAX_PER_PAPER per paper.

    marked is the set of items where NER marked the target gene. The bonus counts only in the normal mode."""
    scored = []
    for item_id in ids:
        wr, mr = word_rank[item_id], meaning_rank[item_id]
        if mode == "word":
            score = 1.0 / (RRF_K + wr)
        elif mode == "meaning":
            score = 1.0 / (RRF_K + mr)
        else:
            score = 1.0 / (RRF_K + wr) + 1.0 / (RRF_K + mr)
            if item_id in marked:
                score += NER_BONUS
        scored.append((item_id, wr, mr, score))
    scored.sort(key=lambda row: (-round(row[3], 10), row[0]))

    kept, per_paper = [], {}
    for item_id, wr, mr, score in scored:
        paper = paper_of(item_id)
        if per_paper.get(paper, 0) >= MAX_PER_PAPER:
            continue
        per_paper[paper] = per_paper.get(paper, 0) + 1
        kept.append({"id": item_id, "kind": "paper", "rank": len(kept) + 1,
                     "word_rank": wr, "meaning_rank": mr, "score": round(score, 4),
                     "ner_marked": item_id in marked})
        if len(kept) == TOP_N:
            break
    return kept


def run_layer5(run_folder, mode="both", use_ner=True):
    """mode: 'both' (normal) or 'word' / 'meaning' for the hybrid-search comparison.
    use_ner=False switches the NER bonus off, to see what it changes."""
    run_folder = Path(run_folder)
    target, disease = read_target(run_folder)
    chunk_ids, chunk_texts, chunk_metas, chunk_vectors = read_vector_db(run_folder)

    # paper chunks (methods left out) and the item each chunk belongs to
    paper_chunks = [i for i, m in enumerate(chunk_metas)
                    if m.get("kind") == "paper"
                    and chunk_texts[i]
                    and "method" not in (m.get("paper_section") or "").lower()]
    item_ids = sorted({chunk_metas[i]["item_id"] for i in paper_chunks})
    item_number = {item_id: n for n, item_id in enumerate(item_ids)}
    owner = np.array([item_number[chunk_metas[i]["item_id"]] for i in paper_chunks], dtype=int)

    # items where the NER model of Layer 3 marked the target gene (Layer 4 saved this on every chunk)
    marked = {chunk_metas[i]["item_id"] for i in paper_chunks if chunk_metas[i].get("target_marked")}
    if not use_ner:
        marked = set()

    # database items: item id -> dossier section
    database = {}
    for m in chunk_metas:
        if m.get("kind") == "database":
            database[m["item_id"]] = m.get("dossier_section", "")
    database_ids = sorted(database)
    print("Layer 5: %d paper items (%d chunks) searched, %d database items"
          % (len(item_ids), len(paper_chunks), len(database_ids)))
    print("Layer 5: NER marked the target in %d of the paper items" % len(marked))
    if not item_ids:
        print("LAYER 5 WARNING: no paper items to search; only database items will be used")

    bm25 = BM25Okapi([tokenize(chunk_texts[i]) for i in paper_chunks]) if item_ids else None
    model = load_model() if item_ids and mode in ("both", "meaning") else None
    paper_vectors = chunk_vectors[paper_chunks] if item_ids else None

    sections = []
    for index, (section, _, _) in enumerate(QUESTIONS):
        question = make_question(index, target, disease)
        evidence = []
        if item_ids:
            word_scores = best_per_item(owner, bm25.get_scores(tokenize(question)), len(item_ids))
            word_rank = ranks_from_scores(item_ids, word_scores)
            if model is not None:
                q = model.encode([question], convert_to_numpy=True, normalize_embeddings=True,
                                 show_progress_bar=False)[0]
                meaning_scores = best_per_item(owner, paper_vectors @ q, len(item_ids))
                meaning_rank = ranks_from_scores(item_ids, meaning_scores)
            else:
                meaning_rank = {i: len(item_ids) for i in item_ids}  # not used in word mode
            if mode == "meaning":
                word_rank = {i: len(item_ids) for i in item_ids}     # not used in meaning mode
            evidence = pick_evidence(item_ids, word_rank, meaning_rank, mode, marked)
        for item_id in database_ids:
            if database[item_id] == section:
                evidence.append({"id": item_id, "kind": "database", "rank": None,
                                 "word_rank": None, "meaning_rank": None, "score": None})
        if not evidence:
            print("LAYER 5 WARNING: no evidence found for section '%s'" % section)
        sections.append({"dossier_section": section, "question": question,
                         "evidence": evidence})

    output = {"meaning_model": MEANING_MODEL, "uses_ner": use_ner, "sections": sections}
    out_path = run_folder / "layer5_evidence.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)
    print("Layer 5 saved %s" % out_path)
    return out_path


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Give one run folder, for example: python layer5_find_evidence.py path/to/run_folder")
    run_layer5(Path(sys.argv[1]))
