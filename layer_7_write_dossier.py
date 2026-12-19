"""LAYER 7: write the dossier.

Reads  layer1_papers.json, layer2_report.json, layer4_knowledge_base.json, layer6_summaries.json
       (and, only to name the models used: layer3_evidence.json and layer5_evidence.json, if they exist)
Writes layer7_dossier.docx

No language model is used here, so nothing new can be added. Claims are copied exactly from Layer 6.

    python layer7_write_dossier.py path/to/run_folder

Steps:
    7.1 load the files
    7.2 number the sources in the order they first appear (one number per paper)
    7.3 write the Word document (python-docx)
    7.4 check the numbers and save
"""
import json
import sys
from datetime import date
from pathlib import Path

from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt

# The seven sections, in the agreed order, and their headings in the document.
SECTIONS = ["overview", "genetic_evidence", "expression", "tractability",
            "pipeline", "safety", "biomarkers"]
HEADINGS = {
    "overview": "Target and disease overview",
    "genetic_evidence": "Genetic evidence",
    "expression": "Where the target is expressed",
    "tractability": "Can it be targeted?",
    "pipeline": "Existing drugs and trials",
    "safety": "Safety",
    "biomarkers": "Biomarkers",
}
NO_EVIDENCE = "No evidence was found in the sources we searched."
STRENGTH_RANK = {"strong": 3, "moderate": 2, "weak": 1}
NOT_AVAILABLE = "not available"


# ---------- Small helpers ----------

def read_json(path, required=True):
    if not path.exists():
        if required:
            raise FileNotFoundError("LAYER 7 STOPPED: %s is missing from %s" % (path.name, path.parent))
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def paper_of(item_id):
    """PMC6609509_s3_p2 -> PMC6609509"""
    return item_id.split("_")[0]


def source_key(item):
    """One number per paper. A database record is its own source."""
    return item["id"] if item.get("kind") == "database" else paper_of(item["id"])


def or_missing(value):
    return value if value else NOT_AVAILABLE


# ---------- 7.1 Load the files ----------

def load_inputs(run_folder):
    layer1 = read_json(run_folder / "layer1_papers.json")
    report = read_json(run_folder / "layer2_report.json")
    kb = read_json(run_folder / "layer4_knowledge_base.json")
    summaries = read_json(run_folder / "layer6_summaries.json")
    layer3 = read_json(run_folder / "layer3_evidence.json", required=False)
    layer5 = read_json(run_folder / "layer5_evidence.json", required=False)

    names = [s.get("dossier_section") for s in summaries.get("sections", [])]
    if names != SECTIONS:
        raise ValueError("LAYER 7 STOPPED: the Layer 6 file must have the seven sections in this order: %s. "
                         "It has: %s" % (SECTIONS, names))
    items = {item["id"]: item for item in kb.get("items", [])}
    for section in summaries["sections"]:
        for claim in section["claims"]:
            for item_id in claim["evidence_ids"]:
                if item_id not in items:
                    raise ValueError("LAYER 7 STOPPED: claim %s uses evidence ID %s, which is not in the "
                                     "Layer 4 file" % (claim["id"], item_id))
    return layer1, report, kb, summaries, layer3, layer5, items


# ---------- 7.2 Number the sources ----------

def number_sources(summaries, items):
    """Numbers go in the order sources first appear in the document.

    Returns (claim_numbers, references)
        claim_numbers[(section, claim number)] = sorted list of source numbers
        references = list of {"number", "item", "evidence_used"} in number order
    """
    number_of, references, claim_numbers = {}, [], {}
    for section in summaries["sections"]:
        for position, claim in enumerate(section["claims"]):
            numbers = set()
            for item_id in claim["evidence_ids"]:
                item = items[item_id]
                key = source_key(item)
                if key not in number_of:
                    number_of[key] = len(references) + 1
                    references.append({"number": number_of[key], "item": item, "evidence_used": []})
                reference = references[number_of[key] - 1]
                if item_id not in reference["evidence_used"]:
                    reference["evidence_used"].append(item_id)
                numbers.add(number_of[key])
            claim_numbers[(section["dossier_section"], position)] = sorted(numbers)
    return claim_numbers, references


# ---------- 7.3 Write the document ----------

def add_link(paragraph, url, text):
    """A clickable link (python-docx has no ready-made one)."""
    if not url.startswith(("http://", "https://")):
        paragraph.add_run(text)
        return
    relation_id = paragraph.part.relate_to(url, RELATIONSHIP_TYPE.HYPERLINK, is_external=True)
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), relation_id)
    run = OxmlElement("w:r")
    properties = OxmlElement("w:rPr")
    colour = OxmlElement("w:color")
    colour.set(qn("w:val"), "0563C1")
    underline = OxmlElement("w:u")
    underline.set(qn("w:val"), "single")
    properties.append(colour)
    properties.append(underline)
    run.append(properties)
    words = OxmlElement("w:t")
    words.text = text
    words.set(qn("xml:space"), "preserve")
    run.append(words)
    link.append(run)
    paragraph._p.append(link)


def shade(cell, fill):
    properties = cell._tc.get_or_add_tcPr()
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:color"), "auto")
    shading.set(qn("w:fill"), fill)
    properties.append(shading)


def add_table(doc, header, rows, widths):
    table = doc.add_table(rows=1, cols=len(header))
    table.style = "Table Grid"
    for column, text in enumerate(header):
        cell = table.rows[0].cells[column]
        cell.text = ""
        cell.paragraphs[0].add_run(text).bold = True
        shade(cell, "D9E2F3")
    for row in rows:
        cells = table.add_row().cells
        for column, text in enumerate(row):
            cells[column].text = str(text)
    table.autofit = False
    for column, width in enumerate(widths):
        table.columns[column].width = Inches(width)
        for row in table.rows:
            row.cells[column].width = Inches(width)
    return table


def strongest(claims):
    if not claims:
        return "none"
    ranked = [c["strength"] for c in claims if c["strength"] in STRENGTH_RANK]
    return max(ranked, key=STRENGTH_RANK.get) if ranked else "conflicting"


def new_document():
    doc = Document()
    for section in doc.sections:
        section.left_margin = section.right_margin = Inches(1)
        section.top_margin = section.bottom_margin = Inches(1)
    zoom = doc.settings.element.find(qn("w:zoom"))          # python-docx's template leaves this one empty
    if zoom is not None and zoom.get(qn("w:percent")) is None:
        zoom.set(qn("w:percent"), "100")
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(11)
    normal.paragraph_format.space_after = Pt(6)
    return doc


def write_document(layer1, report, kb, summaries, layer3, layer5, items, claim_numbers, references):
    target = layer1.get("target") or {}
    disease = layer1.get("disease")                      # None when no disease was given
    symbol = target.get("symbol") or (kb.get("target") or {}).get("symbol") or "target"
    disease_name = (disease or {}).get("official_name")
    today = date.today().isoformat()

    doc = new_document()
    title = "Target dossier: %s" % symbol + (" and %s" % disease_name if disease_name else "")
    doc.core_properties.title = title
    doc.add_heading(title, level=0)
    doc.add_paragraph(today)

    # Summary table
    doc.add_heading("Summary", level=1)
    rows = []
    for section in summaries["sections"]:
        rows.append((HEADINGS[section["dossier_section"]], len(section["claims"]), strongest(section["claims"])))
    add_table(doc, ("Section", "Claims", "Strongest strength"), rows, (3.5, 1.0, 2.0))

    # IDs
    doc.add_heading("Target and disease IDs", level=1)
    id_rows = [("Gene symbol", or_missing(target.get("symbol"))),
               ("Full name", or_missing(target.get("full_name"))),
               ("HGNC", or_missing(target.get("hgnc_id"))),
               ("Ensembl", or_missing(target.get("ensembl_id"))),
               ("UniProt", or_missing(target.get("uniprot_id")))]
    if disease:
        id_rows += [("Disease", or_missing(disease.get("official_name"))),
                    ("Disease ID", or_missing(disease.get("disease_id")))]
    else:
        id_rows.append(("Disease", "none given"))
    add_table(doc, ("Item", "Value"), id_rows, (2.0, 4.5))

    # The seven sections
    claims_written = 0
    for section in summaries["sections"]:
        name = section["dossier_section"]
        doc.add_heading(HEADINGS[name], level=1)
        if not section["claims"]:
            doc.add_paragraph(NO_EVIDENCE)
        for position, claim in enumerate(section["claims"]):
            numbers = claim_numbers[(name, position)]
            paragraph = doc.add_paragraph(style="List Bullet")
            paragraph.add_run(claim["text"])                                     # copied exactly
            paragraph.add_run(" [%s] " % ", ".join(str(n) for n in numbers))
            paragraph.add_run("(strength: %s)" % claim["strength"]).italic = True
            claims_written += 1
        gaps = (section.get("gaps") or "").strip()
        if gaps and not (not section["claims"] and gaps.startswith("No evidence was found")):
            heading = doc.add_paragraph()
            heading.paragraph_format.keep_with_next = True
            heading.add_run("What we did not find").bold = True
            doc.add_paragraph(gaps)

    # How this was made
    doc.add_heading("How this was made", level=1)
    papers_read = sum(1 for row in report if row.get("used"))
    used_databases = sorted({i["source_name"] for i in items.values() if i.get("kind") == "database"})
    failed_papers = layer1.get("databases_that_failed") or []
    failed_facts = kb.get("databases_that_failed") or []
    lines = [
        "Papers searched on: %s. Papers found: %d. Papers read in full: %d."
        % (layer1.get("searched_on", NOT_AVAILABLE), len(layer1.get("papers") or []), papers_read),
        "Knowledge base built on: %s." % kb.get("built_on", NOT_AVAILABLE),
        "Databases used for facts: %s." % (", ".join(used_databases) if used_databases else "none"),
        "Paper databases that failed: %s." % (", ".join(failed_papers) if failed_papers else "none"),
        "Fact databases that failed: %s." % (", ".join(failed_facts) if failed_facts else "none"),
    ]
    if layer3 and layer3.get("ai_model"):
        lines.append("Model used to find gene names and relations: %s." % layer3["ai_model"])
    if layer5 and layer5.get("meaning_model"):
        lines.append("Model used for search by meaning: %s." % layer5["meaning_model"])
    lines.append("Model used to write the claims: %s." % or_missing(summaries.get("model")))
    for line in lines:
        doc.add_paragraph(line, style="List Bullet")

    # Limits
    doc.add_heading("Limits", level=1)
    for line in ("Only open access papers were read.",
                 "Figures and supplementary files were not read.",
                 "Relations between genes were found by matching words, so some are wrong.",
                 "The claims were written by an AI model and need expert review."):
        doc.add_paragraph(line, style="List Bullet")

    # References
    doc.add_heading("References", level=1)
    for reference in references:
        item = reference["item"]
        paragraph = doc.add_paragraph()
        paragraph.paragraph_format.left_indent = Inches(0.3)
        paragraph.paragraph_format.first_line_indent = Inches(-0.3)
        parts = [item.get("title"), item.get("year"), item.get("source_name")]
        paragraph.add_run("[%d] %s " % (reference["number"], ". ".join(p for p in parts if p) + "."))
        link = item.get("link") or ""
        if link:
            add_link(paragraph, link, link)
        paragraph.add_run().add_break()
        paragraph.add_run("Evidence used: %s" % ", ".join(reference["evidence_used"]))
    if not references:
        doc.add_paragraph("No sources were used, because no claims were written.")
    return doc, claims_written


# ---------- 7.4 Check and save ----------

def run_layer7(run_folder):
    run_folder = Path(run_folder)
    layer1, report, kb, summaries, layer3, layer5, items = load_inputs(run_folder)
    claim_numbers, references = number_sources(summaries, items)
    doc, claims_written = write_document(layer1, report, kb, summaries, layer3, layer5, items,
                                         claim_numbers, references)

    claims_in_file = sum(len(s["claims"]) for s in summaries["sections"])
    used = {n for numbers in claim_numbers.values() for n in numbers}
    listed = {r["number"] for r in references}
    problems = []
    if claims_written != claims_in_file:
        problems.append("the document has %d claims but the Layer 6 file has %d" % (claims_written, claims_in_file))
    if used != listed:
        problems.append("source numbers used %s do not match the reference list %s" % (sorted(used), sorted(listed)))
    if problems:
        raise RuntimeError("LAYER 7 STOPPED: " + "; ".join(problems))

    out_path = run_folder / "layer7_dossier.docx"
    doc.save(str(out_path))
    Document(str(out_path))                      # open it again: proves the file is readable
    print("Layer 7: %d claims, %d references" % (claims_written, len(references)))
    print("Layer 7 saved %s" % out_path)
    return out_path


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Give one run folder, for example: python layer7_write_dossier.py path/to/run_folder")
    run_layer7(Path(sys.argv[1]))