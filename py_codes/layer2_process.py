"""
Layer 2: Article Processing
---------------------------
Input : a list of PMC IDs (from Layer 1, Pal's part)
Output: one clean JSON file per article in the folder "processed/"
        (this JSON is what Layer 3, Shreya's part, reads)

How it works:
1. Download the full text of each article as JATS XML from Europe PMC.
   JATS is the standard XML format publishers use for open access papers.
   It already marks titles, sections, tables, figures and references,
   so we do not have to guess them from a PDF.
2. Read the XML and pull out metadata, abstract, sections (paragraph by
   paragraph), tables, figure captions and references.
3. Give every paragraph a unique ID such as "PMC1234567_s2_p3"
   (article PMC1234567, section 2, paragraph 3). Later layers keep this ID
   so every sentence in the final dossier can point back to its source.
4. Save everything as JSON.

Uses only Python's built-in libraries, so nothing extra to install.
Run:  python layer2_process.py PMC1234567 PMC7654321
"""

import json
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

EUROPE_PMC_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid}/fullTextXML"
OUTPUT_DIR = Path("processed")
RAW_DIR = Path("raw_xml")


# ---------- Step 1: download ----------

def download_xml(pmcid):
    """Fetch the JATS XML for one article. Saves a raw copy so we never
    download the same article twice."""
    RAW_DIR.mkdir(exist_ok=True)
    raw_path = RAW_DIR / f"{pmcid}.xml"
    if raw_path.exists():
        return raw_path.read_bytes()

    url = EUROPE_PMC_URL.format(pmcid=pmcid)
    with urllib.request.urlopen(url, timeout=60) as response:
        data = response.read()
    raw_path.write_bytes(data)
    time.sleep(0.5)  # be polite to the server
    return data


# ---------- Step 2: helpers for reading XML ----------

def clean_text(element):
    """Join all the text inside an XML element into one tidy string."""
    if element is None:
        return ""
    return " ".join("".join(element.itertext()).split())


def paragraph_text(p):
    """Like clean_text, but leaves out any table or figure that a
    publisher placed inside the paragraph."""
    parts = []

    def collect(el):
        if el.tag in ("table-wrap", "fig"):
            if el.tail:
                parts.append(el.tail)
            return
        if el.text:
            parts.append(el.text)
        for child in el:
            collect(child)
        if el is not p and el.tail:
            parts.append(el.tail)

    collect(p)
    return " ".join("".join(parts).split())


def find_text(root, path):
    return clean_text(root.find(path))


# ---------- Step 3: extract each part ----------

def get_metadata(root):
    meta = root.find(".//front/article-meta")
    ids = {}
    for aid in meta.findall("article-id"):
        ids[aid.get("pub-id-type")] = (aid.text or "").strip()

    authors = []
    for contrib in meta.findall(".//contrib[@contrib-type='author']"):
        surname = find_text(contrib, ".//surname")
        given = find_text(contrib, ".//given-names")
        if surname or given:
            authors.append(f"{given} {surname}".strip())

    year = find_text(meta, ".//pub-date/year")
    keywords = [clean_text(k) for k in meta.findall(".//kwd")]

    return {
        "pmcid": ids.get("pmcid") or ids.get("pmc", ""),
        "pmid": ids.get("pmid", ""),
        "doi": ids.get("doi", ""),
        "title": find_text(meta, ".//article-title"),
        "journal": find_text(root, ".//journal-title"),
        "year": year,
        "authors": authors,
        "keywords": keywords,
    }


def get_abstract(root):
    abstract = root.find(".//front/article-meta/abstract")
    return clean_text(abstract)


def get_sections(root, pmcid):
    """Walk through the body. Each top-level <sec> becomes one section,
    and every <p> inside it becomes a paragraph with its own ID."""
    body = root.find(".//body")
    sections = []
    if body is None:
        return sections

    top_secs = body.findall("sec")
    if not top_secs:  # some papers have paragraphs with no sections
        top_secs = [body]

    for s_idx, sec in enumerate(top_secs, start=1):
        heading = find_text(sec, "title") or "Body"
        paragraphs = []

        def walk(element, subsection):
            """Visit children in order. Go inside sub-sections (remembering
            their title) but skip tables and figures, because their captions
            are saved separately in get_tables() and get_figures()."""
            for child in element:
                if child.tag in ("table-wrap", "fig"):
                    continue
                if child.tag == "sec":
                    walk(child, find_text(child, "title"))
                elif child.tag == "p":
                    text = paragraph_text(child)
                    if text:
                        p_id = f"{pmcid}_s{s_idx}_p{len(paragraphs) + 1}"
                        paragraphs.append({
                            "paragraph_id": p_id,
                            "subsection": subsection,
                            "text": text,
                        })
                    # a table or figure can sit inside a <p>; captions still
                    # come from get_tables/get_figures, so nothing to add here

        walk(sec, "")
        sections.append({
            "section_number": s_idx,
            "heading": heading,
            "section_type": guess_section_type(heading),
            "paragraphs": paragraphs,
        })
    return sections


def guess_section_type(heading):
    """Map messy headings like 'Materials and Methods' to a standard label.
    Later layers can then ask for 'results' without caring about wording."""
    h = heading.lower()
    for label, words in [
        # Must come first: "Availability of data and materials" would otherwise match "material" -> methods.
        ("back_matter", ["acknowledg", "funding", "author contribution", "availability of data",
                         "data availability", "declaration", "competing interest", "conflict of interest",
                         "ethics", "footnote", "contributor information", "supplementary",
                         "reference", "associated data", "abbreviation",
                         "conflicts of interest", "institutional review board", "informed consent",
                         "authorship contribution", "supporting information"]),
        ("introduction",["intro", "background"]),
        ("methods", ["method", "material", "experimental", "procedure"]),
        ("results", ["result", "finding"]),
        ("discussion", ["discussion"]),
        ("conclusion", ["conclusion", "summary"]),
    ]:
        if any(w in h for w in words):
            return label
    return "other"


def get_tables(root):
    tables = []
    for tw in root.iter("table-wrap"):
        rows = []
        for tr in tw.iter("tr"):
            cells = [clean_text(c) for c in tr if c.tag in ("td", "th")]
            if cells:
                rows.append(cells)
        tables.append({
            "table_id": tw.get("id", ""),
            "label": find_text(tw, "label"),
            "caption": find_text(tw, "caption"),
            "rows": rows,
        })
    return tables


def get_figures(root):
    figures = []
    for fig in root.iter("fig"):
        figures.append({
            "figure_id": fig.get("id", ""),
            "label": find_text(fig, "label"),
            "caption": find_text(fig, "caption"),
        })
    return figures


def get_references(root):
    refs = []
    for ref in root.findall(".//ref-list/ref"):
        ref_ids = {}
        for pid in ref.iter("pub-id"):
            ref_ids[pid.get("pub-id-type")] = (pid.text or "").strip()
        refs.append({
            "ref_id": ref.get("id", ""),
            "title": find_text(ref, ".//article-title"),
            "source": find_text(ref, ".//source"),
            "year": find_text(ref, ".//year"),
            "pmid": ref_ids.get("pmid", ""),
            "doi": ref_ids.get("doi", ""),
            "full_text": clean_text(ref),
        })
    return refs


# ---------- Step 4: put it together ----------

def process_article(pmcid, xml_bytes):
    root = ET.fromstring(xml_bytes)
    meta = get_metadata(root)
    if not meta["pmcid"]:
        meta["pmcid"] = pmcid
    pid = meta["pmcid"] if meta["pmcid"].startswith("PMC") else f"PMC{meta['pmcid']}"
    meta["pmcid"] = pid

    return {
        **meta,
        "abstract": get_abstract(root),
        "sections": get_sections(root, pid),
        "tables": get_tables(root),
        "figures": get_figures(root),
        "references": get_references(root),
        "processing_info": {
            "source": "Europe PMC fullTextXML (JATS)",
            "processed_at": datetime.now(timezone.utc).isoformat(),
        },
    }


def main(pmcids):
    OUTPUT_DIR.mkdir(exist_ok=True)
    for pmcid in pmcids:
        try:
            xml_bytes = download_xml(pmcid)
            article = process_article(pmcid, xml_bytes)
            out = OUTPUT_DIR / f"{pmcid}.json"
            out.write_text(json.dumps(article, indent=2, ensure_ascii=False), encoding="utf-8")
            n_par = sum(len(s["paragraphs"]) for s in article["sections"])
            print(f"OK   {pmcid}: {len(article['sections'])} sections, {n_par} paragraphs, "
                  f"{len(article['tables'])} tables, {len(article['figures'])} figures, "
                  f"{len(article['references'])} references")
        except Exception as e:  # one bad article should not stop the rest
            print(f"FAIL {pmcid}: {e}")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python layer2_process.py PMC1234567 [PMC7654321 ...]")
        sys.exit(1)
    main(sys.argv[1:])
