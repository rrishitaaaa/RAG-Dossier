"""LAYER 4b: build a vector database from layer4_knowledge_base.json.

    pip install chromadb sentence-transformers
    python layer4b_build_vector_db.py path/to/run_folder
    python layer4b_build_vector_db.py path/to/run_folder "is the target essential?"
"""
import json
import sys
from pathlib import Path

import chromadb
from chromadb.utils import embedding_functions

MODEL = "NeuML/pubmedbert-base-embeddings"  # trained for medical literature
BATCH = 100


def load_items(run):
    kb = json.loads((run / "layer4_knowledge_base.json").read_text(encoding="utf-8"))
    return {item["id"]: item for item in kb["items"]}


def open_db(run):
    client = chromadb.PersistentClient(path=str(run / "vector_db"))
    embed = embedding_functions.SentenceTransformerEmbeddingFunction(model_name=MODEL)
    return client, embed


def build(run):
    items = list(load_items(run).values())
    client, embed = open_db(run)
    try:
        client.delete_collection("knowledge")  # start fresh so no old items remain
    except Exception:
        pass  # first run: there is nothing to delete
    collection = client.create_collection(
        "knowledge", embedding_function=embed, metadata={"hnsw:space": "cosine"})

    for start in range(0, len(items), BATCH):
        batch = items[start:start + BATCH]
        collection.add(
            ids=[i["id"] for i in batch],
            documents=[i["text"] for i in batch],
            # Chroma metadata must be simple values. "results" and "data" stay in the JSON.
            metadatas=[{key: str(i.get(key) or "") for key in
                        ("kind", "dossier_section", "source_name", "title", "year", "link", "paper_section")}
                       for i in batch])

    print(f"Indexed {collection.count()} of {len(items)} items")


def search(run, question, n=5, where=None):
    """Return the n closest items, in full. Example filter: where={"kind": "paper"}"""
    items = load_items(run)
    client, embed = open_db(run)
    collection = client.get_collection("knowledge", embedding_function=embed)
    found = collection.query(query_texts=[question], n_results=n, where=where)
    return [items[item_id] for item_id in found["ids"][0]]


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        sys.exit('Usage: python layer4b_build_vector_db.py run_folder ["question"]')
    run = Path(sys.argv[1])
    if len(sys.argv) == 2:
        build(run)
    else:
        for item in search(run, sys.argv[2]):
            print(f"\n[{item['id']}] {item['source_name']} {item['link']}\n{item['text'][:300]}")
