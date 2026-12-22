"""LAYER 5: find evidence.

Takes a question or a claim and finds the items in the Layer 4 knowledge base that answer it.
Nothing is written by a model: every result is an existing item, shown in full with its link
and its Layer 3 results. When nothing is close enough, the answer is "no evidence found".
Needs: pip install chromadb sentence-transformers (and the Layer 4 files in the run folder).

    python layer5_find_evidence.py run_folder "Do loss of function variants in GENE cause DISEASE?"
    python layer5_find_evidence.py run_folder "question" --kind paper --gene GENE --top 15
    python layer5_find_evidence.py run_folder "question" --section safety        (database facts of that section)
    python layer5_find_evidence.py run_folder --file questions.txt               (one question per line)

Writes layer5_evidence.json in the run folder (all questions of the run, in order).

The search is built in six steps. Each step has its own function:
    5.1 load_knowledge_base  read the Layer 4 file and open the vector database
    5.2 make_queries         the question, and two other ways of asking it
    5.3 search_all           run every query and merge the answers into one ranking
    5.4 keep_matching        apply the filters that need the Layer 3 results (gene, study type)
    5.5 group_evidence       database facts first, then paper evidence grouped by Layer 3 relation
    5.6 run_layer5           put everything together, run the checks, save the file
"""
import argparse
import json
import sys
from datetime import date
from pathlib import Path

try:
    from layer4_build_knowledge_base import load_items, open_db
except ImportError:  # the Layer 4 file may still be called layer4.py
    from layer4 import load_items, open_db

PER_QUERY = 30       # how many items each query asks the vector database for
RRF_K = 60           # reciprocal rank fusion constant: a higher number flattens the difference between ranks
MAX_DISTANCE = 0.55  # cosine distance. Items further away than this are marked weak (tune on your own data)
SHOW_CHARS = 400     # how much of the text is printed per item (the JSON keeps all of it)
OPPOSING = "not associated, no effect, negative result, did not"


# ---------- 5.1 Read the Layer 4 file and open the vector database ----------

def load_knowledge_base(run):
    path = run / "layer4_knowledge_base.json"
    if not path.exists():
        raise FileNotFoundError(f"{path.name} is missing from {run}. Run Layer 4 first.")
    kb = json.loads(path.read_text(encoding="utf-8"))
    for key in ("target", "items"):
        if key not in kb:
            raise ValueError(f"layer4_knowledge_base.json has no '{key}'")
    if not (run / "vector_db").exists():
        raise FileNotFoundError(f"no vector_db folder in {run}. Run Layer 4 first.")
    items = load_items(run)
    client, embed = open_db(run)
    collection = client.get_collection("knowledge", embedding_function=embed)
    if collection.count() != len(items):
        print(f"   WARNING: the vector database has {collection.count()} items but the JSON file has {len(items)}. "
              f"Run Layer 4 again.")
    return kb, items, collection


# ---------- 5.2 Three ways of asking ----------

def make_queries(question, target, disease):
    """The question as asked; the question with the target and disease named; and the opposite
    reading, so that evidence against the claim is found as well as evidence for it."""
    symbol = target["symbol"]
    name = (disease or {}).get("official_name") or ""
    queries = [question]
    named = question
    if symbol.lower() not in question.lower():
        named += f" {symbol}"
    if name and name.lower() not in question.lower():
        named += f" {name}"
    if named != question:
        queries.append(named)
    queries.append(f"{named} {OPPOSING}")
    return queries


# ---------- 5.3 Run the queries and merge ----------

def make_where(kind, section):
    conditions = [{"kind": kind}] if kind else []
    if section:
        conditions.append({"dossier_section": section})
    if not conditions:
        return None
    return conditions[0] if len(conditions) == 1 else {"$and": conditions}


def search_all(collection, queries, where, n=PER_QUERY):
    """Reciprocal rank fusion: an item found by several queries, or high in one, comes first.
    Gives a list of (id, score, best distance, how many queries found it)."""
    found = collection.query(query_texts=queries, n_results=n, where=where, include=["distances"])
    merged = {}
    for ids, distances in zip(found["ids"], found["distances"]):
        for rank, (item_id, distance) in enumerate(zip(ids, distances), start=1):
            entry = merged.setdefault(item_id, {"score": 0.0, "distance": distance, "queries": 0})
            entry["score"] += 1.0 / (RRF_K + rank)
            entry["distance"] = min(entry["distance"], distance)
            entry["queries"] += 1
    ranking = sorted(merged.items(), key=lambda pair: (-pair[1]["score"], pair[1]["distance"], pair[0]))
    return [(i, e["score"], e["distance"], e["queries"]) for i, e in ranking]


# ---------- 5.4 Filters that need the Layer 3 results ----------

def keep_matching(ranking, items, gene, study_type):
    """The vector database cannot look inside 'results', so gene and study type are applied here.
    A database item has no Layer 3 results, so these filters keep paper items only."""
    if not (gene or study_type):
        return ranking
    kept = []
    for hit in ranking:
        for r in items[hit[0]]["results"]:
            genes = r.get("genes")
            genes = genes if isinstance(genes, (list, tuple, set)) else [genes]
            if gene and gene.lower() not in (str(g).lower() for g in genes):
                continue
            if study_type and study_type.lower() not in str(r.get("study_type") or "").lower():
                continue
            kept.append(hit)
            break
    return kept


# ---------- 5.5 Group what was found ----------

def hit_record(hit, items, rank):
    item_id, score, distance, queries = hit
    item = items[item_id]
    return {"rank": rank, "score": round(score, 5), "distance": round(distance, 4), "found_by_queries": queries,
            "weak": distance > MAX_DISTANCE, **item}


def group_evidence(ranking, items, top):
    """Database facts first (they are short and exact), then paper evidence grouped by the
    relation that Layer 3 found. A paper item with no Layer 3 result goes under 'no Layer 3 result'."""
    records = [hit_record(hit, items, rank) for rank, hit in enumerate(ranking[:top], start=1)]
    groups = {"database facts": [r for r in records if r["kind"] == "database"]}
    for r in (r for r in records if r["kind"] == "paper"):
        relations = sorted({str(x.get("relation")) for x in r["results"] if x.get("relation")}) or ["no Layer 3 result"]
        for relation in relations:
            groups.setdefault(f"paper evidence: {relation}", []).append(r)
    return records, {name: [r["id"] for r in rs] for name, rs in groups.items() if rs}


def show(question, queries, records, groups):
    strong = [r for r in records if not r["weak"]]
    print(f"\n   QUESTION: {question}")
    for q in queries[1:]:
        print(f"      also asked: {q}")
    if not strong:
        print("   NO EVIDENCE FOUND: nothing in the knowledge base is close enough to this question."
              + (f" (closest item: {records[0]['id']}, distance {records[0]['distance']})" if records else ""))
        return
    by_id = {r["id"]: r for r in records}
    for name, ids in groups.items():
        print(f"\n   {name.upper()} ({len(ids)})")
        for item_id in ids:
            r = by_id[item_id]
            tag = "  [weak match]" if r["weak"] else ""
            where = f", {r['paper_section']}" if r["paper_section"] else ""
            print(f"   #{r['rank']} [{r['id']}] {r['source_name']}{where} ({r['year']}) distance {r['distance']}{tag}")
            print(f"      {r['text'][:SHOW_CHARS]}{'...' if len(r['text']) > SHOW_CHARS else ''}")
            for x in r["results"]:
                print(f"      Layer 3: {x.get('relation')} | {x.get('study_type')} | {x.get('statement')}")
            print(f"      {r['link']}")


# ---------- 5.6 Put everything together, check it and save it ----------

def run_checks(answers, items):
    ids = [r["id"] for a in answers for r in a["evidence"]]
    per_question = [[r["id"] for r in a["evidence"]] for a in answers]
    checks = [
        (all(i in items for i in ids), "every item found is in the knowledge base"),
        (all(len(q) == len(set(q)) for q in per_question), "no item appears twice for one question"),
        (all(r["text"] and r["link"] for a in answers for r in a["evidence"]), "every item has text and a link"),
        (all(a["evidence"] for a in answers), "every question found at least one item"
         + (f" (none for: {[a['question'][:40] for a in answers if not a['evidence']]})" if not all(a["evidence"] for a in answers) else "")),
    ]
    print("\n   CHECKS")
    for ok, name in checks:
        print(f"   [{'PASS' if ok else 'FAIL'}] {name}")
    print(f"   [BY HAND] For 3 questions you know the answer to, check that the right items are in the top 5.")
    print(f"   [BY HAND] Check that items marked weak (distance above {MAX_DISTANCE}) really are off topic. "
          f"If good items are marked weak, raise MAX_DISTANCE.")
    return all(ok for ok, _ in checks)


def run_layer5(run_folder, questions, kind=None, section=None, gene=None, study_type=None, top=10):
    run = Path(run_folder)
    print("   5.1 Reading the Layer 4 files")
    kb, items, collection = load_knowledge_base(run)
    target, disease = kb["target"], kb.get("disease")
    print(f"       {len(items)} items for {target['symbol']}")
    if (gene or study_type) and kind == "database":
        print("   WARNING: gene and study type filters only work on paper items, so a database search will be empty")

    answers = []
    for question in questions:
        queries = make_queries(question, target, disease)               # 5.2
        # With a gene or study type filter we ask for more, because the filter throws items away.
        n = PER_QUERY * (3 if (gene or study_type) else 1)
        ranking = search_all(collection, queries, make_where(kind, section), n)   # 5.3
        ranking = keep_matching(ranking, items, gene, study_type)       # 5.4
        records, groups = group_evidence(ranking, items, top)           # 5.5
        show(question, queries, records, groups)
        answers.append({"question": question, "queries": queries, "evidence": records, "groups": groups,
                        "strong_matches": sum(1 for r in records if not r["weak"])})

    print("\n   5.6 Checking and saving")
    run_checks(answers, items)
    out = {"searched_on": date.today().isoformat(), "knowledge_base_built_on": kb.get("built_on"),
           "target": target, "disease": disease, "max_distance": MAX_DISTANCE,
           "filters": {"kind": kind, "section": section, "gene": gene, "study_type": study_type, "top": top},
           "answers": answers}
    (run / "layer5_evidence.json").write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n   Saved {sum(len(a['evidence']) for a in answers)} items for {len(answers)} question(s) to layer5_evidence.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Layer 5: find evidence in the Layer 4 knowledge base")
    parser.add_argument("run_folder")
    parser.add_argument("question", nargs="?", help="a question or a claim")
    parser.add_argument("--file", help="a text file with one question per line")
    parser.add_argument("--kind", choices=("paper", "database"))
    parser.add_argument("--section", help="dossier_section of the database items, for example safety")
    parser.add_argument("--gene", help="keep paper items where Layer 3 found this gene")
    parser.add_argument("--study-type", dest="study_type", help="keep paper items with this Layer 3 study_type")
    parser.add_argument("--top", type=int, default=10)
    args = parser.parse_args()
    try:
        if bool(args.question) == bool(args.file):
            sys.exit('Give either one "question" or --file questions.txt')
        if args.file:
            lines = Path(args.file).read_text(encoding="utf-8").splitlines()
            questions = [line.strip() for line in lines if line.strip() and not line.startswith("#")]
        else:
            questions = [args.question]
        if not questions:
            sys.exit("No questions were given")
        run_layer5(args.run_folder, questions, args.kind, args.section, args.gene, args.study_type, args.top)
    except Exception as error:
        sys.exit(f"\nSTOPPED: {error}")
