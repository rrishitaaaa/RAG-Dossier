"""LAYER 3: find genes, proteins and the relations between them in the papers from Layer 2.

Steps:
1. An AI model (Polly NER) reads the text and marks gene and protein names.
2. Each name is matched to the official gene list. Names that do not match one gene are not used.
3. Sentences with a relation word (activates, interacts with ...) near a matched gene are kept.
4. Each result is labelled: is it stated, uncertain or negative, is the gene lost or mutated, and the study type.

Results: layer3_evidence.json (for Layer 4) and layer3_results.csv (opens in Excel).
Relations come from matching words, so a person has to check them. The code says that a gene and a
relation word are in the same sentence. It does not say which one acts on the other.
Mouse genes are shown with the human symbol (Shank3 -> SHANK3). The sentence keeps the original name.
"""
import csv
import json
import re
from collections import defaultdict

from layer1_find_papers import genes_called, name_pattern, simple

AI_MODEL = "ElucidataInc/polly-ner-gene-protein"
AI_VERSION = "v0.1.0"

RELATION_WORDS = {
    "activates": r"activat(?:es?|ed)|activation of|upregulat(?:es?|ed|ion of)",
    "inhibits": r"inhibit(?:s|ed)?|inhibition of|suppress(?:es|ed)?|downregulat(?:es?|ed|ion of)",
    "increases": r"increas(?:es?|ed)|enhanc(?:es?|ed)|promot(?:es?|ed)",
    "decreases": r"decreas(?:es?|ed)|reduc(?:es?|ed)|impair(?:s|ed)?|abolish(?:es|ed)?|disrupt(?:s|ed)?",
    "interacts with": r"interact(?:s|ed)? with|interactions? (?:with|between)|bind(?:s|ing)? (?:to|with)|bound to",
    "regulates": r"regulat(?:es?|ed)|modulat(?:es?|ed)|phosphorylat(?:es?|ed)",
    "causes": r"caus(?:es?|ed)|induc(?:es?|ed)|result(?:s|ed)? in|lead(?:s)? to|led to",
    "associated with": r"associated with|correlat(?:es?|ed) with|linked to|implicated in",
    "required for": r"(?:required|necessary|essential|critical) for",
}
NEGATIVE = re.compile(r"\b(not(?! only)|no|never|without|neither|nor|cannot|fail(s|ed)? to|independent of)\b", re.I)
UNCERTAIN = re.compile(r"\b(whether|if|may|might|could|possibly|potentially|hypothesi[sz]ed?|unknown|unclear|to test)\b", re.I)
# "Loss of SHANK3 reduces spines" must not be read as "SHANK3 reduces spines".
LOST_OR_MUTATED = re.compile(
    r"(?i:\b(loss|lack(s|ing)?|absence|deficien\w+|deplet\w+|delet\w+|knock-?(out|down|in)|knock(ed)? (out|down|in)|KO|cKO|null"
    r"|mutants?|mutations?|mutated|haploinsufficien\w+|variants?|disruption|truncat\w+)\b)|[−–-]/[−–-]|\+/[−–-]|Δ|[A-Z]\d{2,4}[A-Z]\b")
# Tables that list lab materials or statistics. They are not findings, so they are left out.
NOT_FINDINGS_TABLE = re.compile(r"\bprimers?\b|list of .*antibod|primary and secondary antibod|antibodies used"
                                r"|reagents?\b|key resources|statistical analys", re.I)
STUDY_WORDS = {
    "human": r"\b(patients?|participants?|probands?|individuals with|cohorts?|families|children|clinical)\b",
    "animal": r"\b(mice|mouse|rats?|zebrafish|monkeys?|marmosets?|macaques?|drosophila|in vivo)\b",
    "cell": r"\b(in vitro|cell lines?|cultured|HEK ?293T?|iPSCs?|transfected|organoids?)\b",
}

# Short forms that mean something else in papers, or a whole family instead of one gene.
NOT_ONE_GENE = {"ASD", "ACC", "PFC", "BLA", "NAC", "CA1", "CA2", "CA3", "WT", "KO", "HT", "HET", "NDD", "PMS",
                "LTP", "LTD", "PSD", "HSYN", "CC1", "LOX", "CRE", "GFP", "HA", "TRAP", "SHANK", "WAVE", "HDAC", "ABI",
                "NT3", "16S", "GRAB", "TWIST", "TWISTER"}
EXTRA_BEFORE = r"^(?:anti[-–]|HA[-–]|GFP[-–]|\d?×?Flag[-–]|WT |KO |mutant |mutated |endogenous |full-length |human |mouse )"
EXTRA_AFTER = (r"[\s\-–]+(?:genes?|proteins?|m?RNAs?|transcripts?|isoforms?|variants?|mutants?|mutations?|alleles?|locus"
               r"|antibody|expression|knockout|KO|cKO|null|deficient|mice|mouse|promoter|transgene|constructs?)$")


# ---------- Step 1: the AI model ----------

def load_ai():
    """Load the AI model. The Mac's graphics chip is used only if it gives the same answer as the processor."""
    import torch
    from transformers import pipeline

    def load(device):
        return pipeline("token-classification", model=AI_MODEL, revision=AI_VERSION,
                        aggregation_strategy="simple", device=device)
    ai = load("cpu")
    if torch.backends.mps.is_available():
        test = "SHANK3 binds to HOMER1, and loss of BDNF reduced GRIN1 in mice."
        fast = load("mps")
        if [(x["start"], x["end"]) for x in fast(test)] == [(x["start"], x["end"]) for x in ai(test)]:
            ai = fast
    ai.tokenizer.model_max_length = 512  # the longest text this model can read at once
    return ai


def split_sentences(text):
    """Return (start, end) of every sentence. Does not split after 'et al.', 'Fig.' or initials."""
    sentences, start = [], 0
    for gap in re.finditer(r"(?<=[.!?])\s+(?=[A-Z0-9(\[])", text):
        if re.search(r"(\b(et al|e\.g|i\.e|vs|Figs?|Refs?|Dr|approx|ca|no)|\b[A-Z])\.$", text[start:gap.start()]):
            continue
        sentences.append((start, gap.start()))
        start = gap.end()
    return sentences + [(start, len(text))]


def read_with_ai(ai, texts):
    """Return the places of gene and protein names in each text, as (start, end).
    The AI can only read a short piece at once, so texts are cut into pieces of up to 800 letters,
    between sentences where possible."""
    parts = []
    for number, text in enumerate(texts):
        start = 0
        ends = [e for _, e in split_sentences(text)]
        while start < len(text):
            fits = [e for e in ends if start < e <= start + 800]
            if fits:
                end = fits[-1]
            else:  # one very long sentence, so cut it at a space
                end = text.rfind(" ", start + 1, start + 800) if len(text) > start + 800 else len(text)
                end = end if end > start else start + 800
            parts.append((number, start, text[start:end]))
            start = end
    found = [[] for _ in texts]
    for (number, start, _), names in zip(parts, ai([p[2] for p in parts], batch_size=16)):
        found[number] += [(start + n["start"], start + n["end"]) for n in names]
    return found


# ---------- Step 2: match names to official genes ----------

def match_gene(name, gene_list):
    """Return the official symbol for a name found in the text, or None.
    'anti-Psd95', 'SHANK3 gene', 'Shank3b' and 'Nlgn3R451C' all lead to their gene."""
    tries = [name.strip(" .,;:()[]+-−–/")]

    def also_try(pattern, replacement="", flags=re.I):
        shorter = re.sub(pattern, replacement, tries[-1], flags=flags).strip(" .,;:()[]+-−–/")
        if shorter != tries[-1]:
            tries.append(shorter)

    also_try(r"[\s(]*[+\-−–]?/.*$")                                   # Shank3+/-  ->  Shank3
    also_try(r"[\s(]+(f|fl|flox|tm\w*)$|(?<=\d)(f|fl|flox)$")         # Shank3 flox  ->  Shank3
    for _ in range(3):
        also_try(EXTRA_BEFORE)
        also_try(EXTRA_AFTER)
    also_try(r"\s*(Δ|exons? |(?<=\d)[De]+(?=\d)).*$", flags=0)        # Shank3Δe4-22  ->  Shank3
    also_try(r"(?<=\d)[A-Z]\d+[A-Z*]$", flags=0)                      # Nlgn3R451C  ->  Nlgn3
    also_try(r"(?<=\d)([a-gA-G]|[αβγ]+)$", flags=0)                   # Shank3b  ->  Shank3

    for attempt in tries:
        if len(attempt) < 2 or simple(attempt) in NOT_ONE_GENE or not re.search("[A-Za-z]", attempt):
            continue
        spellings = [attempt]
        for greek, word, letter in (("α", "alpha", "A"), ("β", "beta", "B"), ("γ", "gamma", "G"), ("κ", "kappa", "K")):
            if greek in attempt:
                spellings += [attempt.replace(greek, word), attempt.replace(greek, letter)]
        for spelling in spellings:
            genes = genes_called(spelling, gene_list)
            if len(genes) > 1:
                return None  # the name is shared by several genes, so do not guess
            # Short nicknames without a number (HCN, LPS, AAV) usually mean something else, so a
            # short name is only trusted when it is the official symbol.
            short = len(attempt) < 3 or (len(attempt) < 4 and not re.search(r"\d", attempt))
            if genes and (not short or genes[0]["symbol"] == simple(attempt)):
                return genes[0]["symbol"]
    return None


def find_genes(text, places, target, gene_list, known):
    """Return the matched genes in one text: [{symbol, text, start, end}]."""
    found = []
    for start, end in places:
        name = text[start:end]
        if name not in known:
            known[name] = match_gene(name, gene_list)
        if known[name]:
            found.append({"symbol": known[name], "text": name, "start": start, "end": end})
    # Also look for the target directly, in case the AI missed it.
    for name in target["search_names"]:
        for hit in re.finditer(name_pattern(name), text, re.I):
            if not any(f["symbol"] == target["symbol"] and f["start"] < hit.end() and hit.start() < f["end"] for f in found):
                found.append({"symbol": target["symbol"], "text": hit.group(0), "start": hit.start(), "end": hit.end()})
    return sorted(found, key=lambda f: f["start"])


# ---------- Steps 3 and 4: relations and labels ----------

def study_type(*texts):
    """Use the sentence first. If it does not say, use the paragraph, then the title and abstract."""
    for text in texts:
        types = [kind for kind, words in STUDY_WORDS.items() if re.search(words, text, re.I)]
        if types:
            return " + ".join(types)
    return "not stated"


def find_relations(text, genes):
    """Sentences where a relation word has a matched gene within 8 words of it."""
    relations = []
    for s_start, s_end in split_sentences(text):
        sentence = text[s_start:s_end]
        here = [g for g in genes if s_start <= g["start"] < s_end]
        for relation, words in RELATION_WORDS.items():
            for hit in re.finditer(rf"\b(?:{words})\b", sentence, re.I):
                word_start, word_end = s_start + hit.start(), s_start + hit.end()
                before = [g for g in here if g["end"] <= word_start and len(text[g["end"]:word_start].split()) <= 8]
                after = [g for g in here if g["start"] >= word_end and len(text[word_end:g["start"]].split()) <= 8]
                if not before and not after:
                    continue
                just_before = " ".join(sentence[:hit.start()].split()[-5:])
                if NEGATIVE.search(just_before) and "whether or not" not in sentence.lower():
                    statement = "negative"
                elif UNCERTAIN.search(sentence):
                    statement = "uncertain"
                else:
                    statement = "stated"
                relations.append({
                    "genes": list(dict.fromkeys(g["symbol"] for g in before + after)), "relation": relation,
                    "word_found": hit.group(0), "statement": statement, "sentence": sentence})
                break  # one result for each kind of relation in a sentence
    return relations


# ---------- Run Layer 3 ----------

def pieces_of(paper):
    """Every piece of text in a paper, with its ID."""
    if paper["abstract"]["text"]:
        yield {"id": paper["abstract"]["id"], "kind": "abstract", "section": "Abstract", "text": paper["abstract"]["text"]}
    for section in paper["sections"]:
        for p in section["paragraphs"]:
            yield {"id": p["id"], "kind": "paragraph", "section": section["heading"], "text": p["text"]}
    for table in paper["tables"]:
        for row in table["rows"]:
            yield {"id": row["id"], "kind": "table row", "section": table["title"], "text": row["text"]}


def run_layer3(papers, target, gene_list, output_folder, ai):
    results, mentions, known = [], defaultdict(list), {}
    for number, paper in enumerate(papers, start=1):
        pieces = list(pieces_of(paper))
        places = read_with_ai(ai, [p["text"] for p in pieces])
        count = len(results)
        for piece, spots in zip(pieces, places):
            if piece["kind"] == "table row" and NOT_FINDINGS_TABLE.search(piece["section"] + " " + piece["text"][:150]):
                continue
            genes = find_genes(piece["text"], spots, target, gene_list, known)
            for g in genes:
                mentions[g["symbol"]].append({"text": g["text"], "source_id": piece["id"]})
            if piece["kind"] == "table row":
                symbols = list(dict.fromkeys(g["symbol"] for g in genes))
                found = [{"genes": symbols, "relation": "table data", "word_found": "", "statement": "stated",
                          "sentence": piece["text"]}] if symbols else []
            elif "method" in piece["section"].lower():
                found = []  # methods say how the work was done, not what was found
            else:
                found = find_relations(piece["text"], genes)
            for f in found:
                results.append({**f, "about_target": target["symbol"] in f["genes"],
                                "lost_or_mutated": bool(LOST_OR_MUTATED.search(f["sentence"])),
                                "study_type": study_type(f["sentence"], piece["text"],
                                                         paper["title"] + " " + paper["abstract"]["text"]),
                                "source_id": piece["id"], "section": piece["section"], "pmcid": paper["pmcid"],
                                "paper_title": paper["title"], "year": paper["year"], "link": paper["link"]})
        print(f"   Paper {number} of {len(papers)}: {paper['pmcid']}, {len(results) - count} results", flush=True)

    results.sort(key=lambda r: not r["about_target"])  # results about the target come first
    genes = [{"symbol": s, "times_found": len(m), "papers": len({x["source_id"].split("_")[0] for x in m}), "mentions": m}
             for s, m in sorted(mentions.items(), key=lambda item: -len(item[1]))]
    evidence = {"target": target, "ai_model": f"{AI_MODEL} {AI_VERSION}", "results": results, "genes": genes,
                "names_not_matched": sorted(n for n, symbol in known.items() if not symbol)}
    (output_folder / "layer3_evidence.json").write_text(json.dumps(evidence, indent=2, ensure_ascii=False), encoding="utf-8")

    with open(output_folder / "layer3_results.csv", "w", newline="", encoding="utf-8-sig") as file:
        table = csv.writer(file)
        table.writerow(["No.", "Genes", "Relation", "Word found", "Sentence or table row", "Statement",
                        "Lost or mutated gene?", "Study type", "About target?", "Section", "Source ID", "Paper",
                        "Year", "Link", "Correct? (yes/no)"])
        for n, r in enumerate(results, start=1):
            table.writerow([n, ", ".join(r["genes"]), r["relation"], r["word_found"], r["sentence"], r["statement"],
                            "yes" if r["lost_or_mutated"] else "no", r["study_type"],
                            "yes" if r["about_target"] else "no", r["section"], r["source_id"], r["paper_title"],
                            r["year"], r["link"], ""])
    return results, genes
