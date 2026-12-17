"""
Layer 3 — Biomedical Information Extraction
Consumes Layer 2 per-article JSON files and emits normalized entities,
relations, experimental evidence, and provenance-linked extraction records.

No cell-line normalization or chemical normalization is performed.
"""
from __future__ import annotations
import argparse, json, re, sys, time
from pathlib import Path
from datetime import datetime, timezone
from typing import Any
import requests

HEADERS = {"User-Agent": "SAILS-Layer3/1.0 (academic biomedical research)"}
TIMEOUT = 25

def get_json(url: str, *, params=None, headers=None):
    r = requests.get(url, params=params, headers=headers or HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()

def flatten_article(article: dict) -> list[dict]:
    """Return source text units while retaining Layer 2 paragraph/table/figure IDs."""
    units = []
    pmcid = article.get("pmcid") or article.get("pmid") or article.get("doi") or article.get("title","unknown")
    if article.get("abstract"):
        units.append({"source_id": f"{pmcid}_abstract", "source_type": "abstract",
                      "section": "abstract", "text": article["abstract"]})
    for sec in article.get("sections", []):
        for p in sec.get("paragraphs", []):
            units.append({"source_id": p.get("paragraph_id") or f"{pmcid}_paragraph_{len(units)}",
                          "source_type": "paragraph", "section": sec.get("heading",""),
                          "section_type": sec.get("section_type","other"),
                          "text": p.get("text","")})
    for i, table in enumerate(article.get("tables", []), 1):
        rows = [" | ".join(map(str,row)) for row in table.get("rows",[])]
        txt = " ".join(filter(None,[table.get("label",""),table.get("caption","")," ".join(rows)]))
        if txt.strip():
            units.append({"source_id": table.get("table_id") or f"{pmcid}_table_{i}",
                          "source_type":"table","section":"table","text":txt})
    for i, fig in enumerate(article.get("figures",[]),1):
        txt = " ".join(filter(None,[fig.get("label",""),fig.get("caption","")]))
        if txt.strip():
            units.append({"source_id":fig.get("figure_id") or f"{pmcid}_figure_{i}",
                          "source_type":"figure_caption","section":"figure","text":txt})
    return units

def hgnc_lookup(symbol: str) -> dict:
    """Resolve approved human gene nomenclature and aliases using HGNC REST."""
    url = f"https://rest.genenames.org/fetch/symbol/{requests.utils.quote(symbol, safe='')}"
    data = get_json(url, headers={**HEADERS, "Accept":"application/json"})
    docs = data.get("response",{}).get("docs",[])
    if not docs:
        # HGNC search can find alias/synonym matches; fetch first candidate by HGNC ID.
        search_url = f"https://rest.genenames.org/search/{requests.utils.quote(symbol, safe='')}"
        found = get_json(search_url, headers={**HEADERS, "Accept":"application/json"})
        candidates = found.get("response",{}).get("docs",[])
        if candidates:
            hid = candidates[0].get("hgnc_id","").replace("HGNC:","")
            if hid:
                data = get_json(f"https://rest.genenames.org/fetch/hgnc_id/{hid}",
                                headers={**HEADERS,"Accept":"application/json"})
                docs = data.get("response",{}).get("docs",[])
    if not docs:
        return {"status":"not_found","query":symbol,"source":"HGNC"}
    d=docs[0]
    return {"status":"resolved","query":symbol,"approved_symbol":d.get("symbol"),
            "hgnc_id":d.get("hgnc_id"),"approved_name":d.get("name"),
            "alias_symbols":d.get("alias_symbol",[]),"prev_symbols":d.get("prev_symbol",[]),
            "ensembl_gene_id":d.get(" Ensembl_gene_id") or d.get("ensembl_gene_id"),
            "entrez_id":d.get("entrez_id"),"locus_type":d.get("locus_type"),
            "source":"HGNC","url":f"https://www.genenames.org/data/gene-symbol-report/#!/hgnc_id/{d.get('hgnc_id','').replace('HGNC:','')}"}

def uniprot_lookup(gene_symbol: str, organism_id: int=9606) -> dict:
    """Retrieve UniProtKB protein accession and functional annotations."""
    params={"query":f"(gene:{gene_symbol}) AND (organism_id:{organism_id})",
            "format":"json","size":5,
            "fields":"accession,protein_name,gene_names,organism_name,cc_function,cc_subcellular_location"}
    data=get_json("https://rest.uniprot.org/uniprotkb/search",params=params)
    results=[]
    for x in data.get("results",[]):
        genes=x.get("genes",[])
        gn=[]
        for g in genes:
            gn += [v.get("value") for v in g.get("geneName",[]) if v.get("value")]
        desc=x.get("proteinDescription",{})
        rec={"accession":x.get("primaryAccession"),"gene_names":gn,
             "organism":x.get("organism",{}).get("scientificName"),
             "protein_name":desc.get("recommendedName",{}).get("fullName",{}).get("value")
                or (desc.get("submissionNames",[{}])[0].get("fullName",{}).get("value")),
             "functions":[c.get("texts",[{}])[0].get("value") for c in x.get("comments",[])
                          if c.get("commentType")=="FUNCTION" and c.get("texts")],
             "subcellular_locations":[loc.get("location",{}).get("value")
                 for c in x.get("comments",[]) if c.get("commentType")=="SUBCELLULAR_LOCATION"
                 for sub in c.get("subcellularLocations",[]) for loc in [sub.get("location",{})]]}
        results.append(rec)
    return {"status":"resolved" if results else "not_found","query":gene_symbol,
            "organism_id":organism_id,"results":results,"source":"UniProt",
            "url":f"https://www.uniprot.org/uniprotkb?query=gene%3A{gene_symbol}%20AND%20organism_id%3A{organism_id}"}

def hpa_lookup(gene_symbol: str) -> dict:
    """Fetch HPA gene-level annotations; per-gene JSON is preferred where available."""
    try:
        # HPA's documented custom download API. Keep fields to stable gene/protein/tissue/function fields.
        params={"search":gene_symbol,"format":"json",
                "columns":"g,gs,eg,gd,up,pc,upbp,up_mf,di,pe,evih,eviu,rnats,rnatd,rnatss,rnatsm",
                "compress":"no"}
        data=get_json("https://www.proteinatlas.org/api/search_download.php",params=params)
        if isinstance(data,dict):
            rows=data.get("data",data.get("results",[data]))
        else: rows=data
        if not isinstance(rows,list): rows=[rows]
        # Exact symbol match first to avoid returning a loose search hit.
        exact=[r for r in rows if str(r.get("Gene","")).upper()==gene_symbol.upper()
               or str(r.get("g","")).upper()==gene_symbol.upper()]
        chosen=exact or rows[:1]
        return {"status":"resolved" if chosen else "not_found","query":gene_symbol,
                "records":chosen[:5],"source":"Human Protein Atlas",
                "url":f"https://www.proteinatlas.org/search/{gene_symbol}"}
    except Exception as e:
        return {"status":"unavailable","query":gene_symbol,"records":[],
                "source":"Human Protein Atlas","error":str(e),
                "url":f"https://www.proteinatlas.org/search/{gene_symbol}"}

def build_target_context(gene: str, organism_id: int=9606) -> dict:
    out={"input_gene":gene,"organism_id":organism_id,"retrieved_at_utc":datetime.now(timezone.utc).isoformat()}
    for name,fn in [("hgnc",lambda:hgnc_lookup(gene)),
                    ("uniprot",lambda:uniprot_lookup(gene,organism_id)),
                    ("hpa",lambda:hpa_lookup(gene))]:
        try: out[name]=fn()
        except Exception as e: out[name]={"status":"unavailable","error":str(e),"source":name}
    h=out.get("hgnc",{})
    aliases={gene.upper(),str(h.get("approved_symbol","")).upper()}
    for x in (h.get("alias_symbols") or [])+(h.get("prev_symbols") or []):
        aliases.add(str(x).upper())
    out["gene_aliases"] = sorted(x for x in aliases if x)
    return out

def extract_gene_mentions(text: str, aliases: list[str]) -> list[dict]:
    """Exact alias matching; avoids treating every uppercase token as a gene."""
    hits=[]
    for alias in sorted(set(aliases),key=len,reverse=True):
        if not alias: continue
        pattern=r"(?<![A-Za-z0-9])"+re.escape(alias)+r"(?![A-Za-z0-9])"
        for m in re.finditer(pattern,text,re.I):
            hits.append({"text":m.group(0),"normalized_gene":alias.upper(),
                         "start":m.start(),"end":m.end(),"normalization":"HGNC_alias_match"})
    # unique spans
    unique={(h["start"],h["end"]):h for h in hits}
    return sorted(unique.values(),key=lambda x:x["start"])

def extract_protein_mentions(text: str, target_names: list[str]) -> list[dict]:
    hits=[]
    for name in target_names:
        if not name: continue
        for m in re.finditer(r"(?<![A-Za-z0-9])"+re.escape(name)+r"(?![A-Za-z0-9])",text,re.I):
            hits.append({"text":m.group(0),"normalized_protein":name,"start":m.start(),"end":m.end()})
    return hits

RELATION_PATTERNS = [
    ("activates",r"\b(?:activates?|activation of|upregulat(?:es|ed|ion of))\b"),
    ("inhibits",r"\b(?:inhibits?|inhibition of|downregulat(?:es|ed|ion of))\b"),
    ("associates_with",r"\b(?:associated with|correlat(?:es|ed) with|linked to)\b"),
    ("interacts_with",r"\b(?:interacts? with|binds? to|binding to)\b"),
    ("required_for",r"\b(?:required for|necessary for|essential for)\b"),
    ("induces",r"\b(?:induces?|promotes?|drives?)\b"),
    ("increases",r"\b(?:increases?|elevates?|enhances?)\b"),
    ("decreases",r"\b(?:decreases?|reduces?|diminishes?)\b"),
]
def extract_relations(text: str, gene_mentions: list[dict], unit: dict) -> list[dict]:
    rel=[]
    for label,pat in RELATION_PATTERNS:
        for m in re.finditer(pat,text,re.I):
            # Capture a bounded context around the relation; downstream review is expected.
            left=text[max(0,m.start()-180):m.start()].strip()
            right=text[m.end():min(len(text),m.end()+180)].strip()
            if not left or not right: continue
            rel.append({"subject_context":left[-180:],"predicate":label,
                        "object_context":right[:180],"trigger":m.group(0),
                        "source_id":unit["source_id"],"section":unit.get("section"),
                        "extraction_method":"pattern_based_candidate"})
    return rel

EXPERIMENT_TERMS = re.compile(
 r"\b(?:western blot|immunohistochem(?:istry|ical)|IHC|qPCR|RT[- ]PCR|RNA[- ]seq|"
 r"ChIP[- ]seq|CRISPR|knockout|knockdown|overexpression|transfection|"
 r"flow cytometry|mass spectrometry|animal model|xenograft|organoid|"
 r"clinical trial|cohort|randomized|patients?|biopsy|survival analysis)\b",re.I)
RESULT_TERMS = re.compile(r"\b(?:showed|demonstrated|observed|revealed|significant(?:ly)?|"
                          r"increased|decreased|reduced|enhanced|associated|survival|"
                          r"response|resistance|sensitivity|p\s*[<=>])\b",re.I)

def extract_experimental_evidence(units: list[dict], aliases: list[str]) -> list[dict]:
    evidence=[]
    for u in units:
        txt=u.get("text","")
        if not txt: continue
        methods=[m.group(0) for m in EXPERIMENT_TERMS.finditer(txt)]
        if not methods: continue
        gene_hits=extract_gene_mentions(txt,aliases)
        # Capture result-like sentences, otherwise preserve the whole source unit as a candidate.
        sentences=re.split(r"(?<=[.!?])\s+",txt)
        selected=[s.strip() for s in sentences if EXPERIMENT_TERMS.search(s) or RESULT_TERMS.search(s)]
        if not selected: selected=[txt]
        evidence.append({"source_id":u["source_id"],"source_type":u["source_type"],
                         "section":u.get("section"),"section_type":u.get("section_type"),
                         "target_mentions":gene_hits,"methods_or_models":sorted(set(methods)),
                         "evidence_text":selected[:8],
                         "evidence_class":classify_evidence(u,txt),
                         "requires_human_review":True})
    return evidence

def classify_evidence(unit: dict,text: str) -> str:
    st=(unit.get("section_type") or unit.get("section","")).lower()
    if "clinical trial" in text.lower() or re.search(r"\bpatients?\b|\bcohort\b|\brandomized\b",text,re.I):
        return "clinical_or_patient_evidence"
    if re.search(r"\b(mice|mouse|murine|xenograft|in vivo|animal model)\b",text,re.I):
        return "in_vivo_preclinical"
    if re.search(r"\b(cell line|in vitro|organoid|culture|transfection|western blot|CRISPR)\b",text,re.I):
        return "in_vitro_or_mechanistic"
    if st=="results": return "reported_results"
    if st=="methods": return "methods_description"
    return "experimental_candidate"

def load_biomedical_ner(model_name: str = "en_ner_bionlp13cg_md"):
    """Load optional scispaCy/BioNLP13CG NER; return None when not installed."""
    if not model_name or model_name.lower() == "none":
        return None
    try:
        import spacy
        return spacy.load(model_name)
    except Exception as exc:
        print(f"Optional biomedical NER model unavailable ({model_name}): {exc}. "
              "Continuing with target-focused HGNC alias matching.")
        return None

def extract_biomedical_ner(nlp, text: str) -> list[dict]:
    if nlp is None or not text.strip():
        return []
    doc = nlp(text)
    found=[]
    for ent in doc.ents:
        label=ent.label_.lower()
        # Keep gene/protein-like entities only; no cell or chemical normalization.
        if "gene" in label or "protein" in label or "gene_or_gene_product" in label:
            found.append({"text":ent.text,"label":ent.label_,
                          "start":ent.start_char,"end":ent.end_char,
                          "normalization_status":"not_normalized"})
    return found

def process_article(article: dict, target: dict, nlp=None) -> dict:
    units=flatten_article(article)
    aliases=target.get("gene_aliases",[target.get("input_gene","")])
    protein_names=[]
    for rec in target.get("uniprot",{}).get("results",[]):
        if rec.get("protein_name"): protein_names.append(rec["protein_name"])
    entities=[]; relations=[]
    for u in units:
        txt=u.get("text","")
        genes=extract_gene_mentions(txt,aliases)
        proteins=extract_protein_mentions(txt,protein_names)
        biomedical_ner=extract_biomedical_ner(nlp,txt)
        if genes or proteins or biomedical_ner:
            entities.append({"source_id":u["source_id"],"section":u.get("section"),
                             "gene_mentions":genes,"protein_mentions":proteins,
                             "biomedical_ner_mentions":biomedical_ner})
        relations.extend(extract_relations(txt,genes,u))
    evidence=extract_experimental_evidence(units,aliases)
    return {"article":{"pmcid":article.get("pmcid"),"pmid":article.get("pmid"),
                       "doi":article.get("doi"),"title":article.get("title"),
                       "journal":article.get("journal"),"year":article.get("year"),
                       "url":article.get("url")},
            "entity_mentions":entities,"relation_candidates":relations,
            "experimental_evidence":evidence,
            "source_unit_count":len(units)}

def run(input_path: Path, gene: str, output_dir: Path, organism_id: int=9606,
        ner_model: str="en_ner_bionlp13cg_md"):
    output_dir.mkdir(parents=True,exist_ok=True)
    nlp=load_biomedical_ner(ner_model)
    files=[input_path] if input_path.is_file() else sorted(input_path.glob("*.json"))
    if not files: raise FileNotFoundError(f"No JSON article files found in {input_path}")
    target=build_target_context(gene,organism_id)
    all_articles=[]; errors=[]
    for fp in files:
        try:
            article=json.loads(fp.read_text(encoding="utf-8"))
            result=process_article(article,target,nlp)
            all_articles.append(result)
            print(f"OK {fp.name}: {len(result['entity_mentions'])} entity-bearing units, "
                  f"{len(result['relation_candidates'])} relation candidates, "
                  f"{len(result['experimental_evidence'])} evidence candidates")
        except Exception as e:
            errors.append({"file":str(fp),"error":str(e)})
            print(f"FAIL {fp.name}: {e}")
    payload={"layer":"Layer 3 - Biomedical Information Extraction",
             "workflow":{"input":"Layer 2 processed article JSON",
                         "modules":["gene/protein mention detection","HGNC gene normalization",
                                    "UniProt protein mapping","HPA annotation retrieval",
                                    "optional BioNLP13CG biomedical NER (gene/protein mentions)",
                                    "relation extraction","experimental evidence extraction"],
                         "excluded":["cell normalization","chemical normalization"],
                         "note":"Rule-based relation/evidence extraction produces candidates for expert review; it is not a validated clinical assertion."},
             "target_context":target,
             "summary":{"input_files":len(files),"processed_articles":len(all_articles),
                        "errors":len(errors),"entity_bearing_units":sum(len(a["entity_mentions"]) for a in all_articles),
                        "relation_candidates":sum(len(a["relation_candidates"]) for a in all_articles),
                        "experimental_evidence_candidates":sum(len(a["experimental_evidence"]) for a in all_articles)},
             "articles":all_articles,"errors":errors,
             "generated_at_utc":datetime.now(timezone.utc).isoformat()}
    out=output_dir/f"layer3_{re.sub(r'[^A-Za-z0-9_-]+','_',gene)}.json"
    out.write_text(json.dumps(payload,indent=2,ensure_ascii=False),encoding="utf-8")
    return out

def main():
    p=argparse.ArgumentParser(description="Run SAILS Layer 3 on Layer 2 processed JSON.")
    p.add_argument("--input",required=True,help="Layer 2 processed/ directory or one article JSON")
    p.add_argument("--gene",required=True,help="Target gene symbol, e.g. BRCA1")
    p.add_argument("--organism-id",type=int,default=9606,help="NCBI taxonomy ID (default human=9606)")
    p.add_argument("--output",default="outputs",help="Output directory")
    p.add_argument("--ner-model",default="en_ner_bionlp13cg_md",
                   help="Optional installed spaCy/scispaCy model; use 'none' to disable")
    args=p.parse_args()
    out=run(Path(args.input),args.gene,Path(args.output),args.organism_id,args.ner_model)
    print(f"\nLayer 3 complete: {out}")

if __name__=="__main__": main()
