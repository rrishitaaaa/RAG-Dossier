"""LAYER 2: download each open access paper and cut it into labelled pieces.

Kept, each with its own ID:
    abstract      PMC123_abstract
    paragraph     PMC123_s3_p2          (section 3, paragraph 2)
    table row     PMC123_table1_row4    (with the column name next to every value)
Also saved: title, authors, journal, year, DOI, licence and the reference list.
Left out: figures and captions, supplementary files, and sections that are not science (funding etc.).

Results: one JSON file per paper in layer2_papers, and layer2_report.json.
"""
import json
import re
import time
import xml.etree.ElementTree as ET

import requests

EUROPE_PMC_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/{}/fullTextXML"
NCBI_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"

# Sections that are not science, recognised by their heading or by the label the publisher gave them.
NOT_SCIENCE_HEADINGS = re.compile(
    r"acknowledg|^funding|financial support|conflicts? of interest|competing (financial )?interest|disclosure"
    r"|^declarations?|authors?.{0,3} contribution|contribution statement|contributor info"
    r"|(data|code|materials?) availability|availability of (data|code|materials?)|associated data"
    r"|^footnotes?|^abbreviations?|^ethic|review board|informed consent|consent (for|to) (publication|participate)"
    r"|supplementa(ry|l) (material|info|data|file)|supporting info|^online content|^peer review"
    r"|publisher.s note|generative ai|^additional info|reporting summary|^references?\b", re.I)
NOT_SCIENCE_LABELS = {"associated-data", "ref-list", "supplementary-material", "fn-group", "contrib-info",
                      "ack", "COI-statement", "glossary", "app"}


class CannotUse(Exception):
    """The paper cannot be used. The message says why."""


# ---------- Step 1: download ----------

def from_europe_pmc(pmcid):
    reply = requests.get(EUROPE_PMC_URL.format(pmcid), timeout=30)
    reply.raise_for_status()
    return ET.fromstring(reply.content)


def from_ncbi(pmcid):
    reply = requests.get(NCBI_URL, params={"db": "pmc", "id": pmcid[3:], "retmode": "xml"}, timeout=30)
    reply.raise_for_status()
    root = ET.fromstring(reply.content)
    return root if root.tag == "article" else root.find("article")


def download(pmcid, folder):
    """Get the paper's XML. Uses the saved copy if there is one. Tries two websites, twice each."""
    file = folder / f"{pmcid}.xml"
    if file.exists():
        return ET.parse(file).getroot()
    for attempt in range(2):
        for get_paper in (from_europe_pmc, from_ncbi):
            try:
                root = get_paper(pmcid)
            except (requests.RequestException, ET.ParseError):
                continue
            if root is not None and root.find("body") is not None:
                folder.mkdir(parents=True, exist_ok=True)
                file.write_bytes(ET.tostring(root, encoding="utf-8"))
                time.sleep(0.5)  # be polite to the website
                return root
        time.sleep(2)
    raise CannotUse("full text could not be downloaded from Europe PMC or NCBI")


# ---------- Step 2: get clean text out of the XML ----------

SKIP = {"fig", "fig-group", "table-wrap", "table-wrap-group", "supplementary-material", "tex-math"}
NEEDS_SPACE = {"title", "p", "sec", "list-item", "label", "td", "th", "break", "disp-formula"}


def is_raised_citation(element):
    """True for small raised citation numbers, such as the 12 in SHANK3(12)."""
    citations = [x for x in element.iter("xref") if x.get("ref-type") == "bibr"]
    return bool(citations) and (element.tag == "sup" or
                                element.tag == "xref" and element.find(".//sup") is not None)


def text_of(element):
    """All the text inside an element. Raised citations become [12], so SHANK3 never turns into SHANK312."""
    if element is None:
        return ""
    parts = []

    def collect(e):
        if not isinstance(e.tag, str) or e.tag in SKIP:
            return
        if is_raised_citation(e):
            parts.append(" [" + "".join(e.itertext()).strip(" []") + "] ")
            return
        space = " " if e.tag in NEEDS_SPACE else ""
        parts.append(space + (e.text or ""))
        for child in e:
            collect(child)
            parts.append(child.tail or "")
        parts.append(space)

    collect(element)
    return re.sub(r"\] ([.,;:)])", r"]\1", " ".join("".join(parts).split()))


# ---------- Step 3: checks ----------

def check_paper(root, pmcid, pmid):
    """Make sure this is the right paper and that it is open access. Returns the licence text."""
    ids = {i.get("pub-id-type"): (i.text or "").strip() for i in root.findall("front/article-meta/article-id")}
    found = ids.get("pmcid") or ids.get("pmc") or ""
    if found and found.replace("PMC", "") != pmcid[3:]:
        raise CannotUse(f"the website sent a different paper ({found})")
    if pmid and ids.get("pmid") and ids["pmid"] != pmid:
        raise CannotUse(f"this PMCID belongs to a different paper (PMID {ids['pmid']})")

    licence = root.find("front/article-meta/permissions")
    licence = " ".join(" ".join(licence.itertext()).split()) if licence is not None else ""
    labels = {m.findtext("meta-name"): m.findtext("meta-value") for m in root.iter("custom-meta")}
    if labels.get("pmc-prop-open-access") == "yes" or re.search(
            r"creative\s?commons|open[- ]access|\bCC[- ]BY|\bCC0\b", licence, re.I):
        return licence or "Marked as open access by PMC"
    raise CannotUse("no open access licence found")


def remove_unwanted(root):
    """Delete reviewer reports and sections that are not science."""
    for parent in list(root.iter()):
        for child in list(parent):
            heading = text_of(child.find("title")) if child.tag == "sec" else ""
            if child.tag in ("sub-article", "response", "glossary") or child.tag == "sec" and (
                    child.get("sec-type") in NOT_SCIENCE_LABELS or NOT_SCIENCE_HEADINGS.search(heading)):
                parent.remove(child)


# ---------- Step 4: cut the paper into pieces ----------

def get_abstract(root):
    abstracts = root.findall("front/article-meta/abstract")
    main = [a for a in abstracts if not a.get("abstract-type")]  # skips picture and one-line abstracts
    return re.sub(r"^abstract\s+", "", text_of(main[0]), flags=re.I) if main else ""


def get_sections(root, pmcid):
    sections = []

    def read(element, paragraphs, subheading):
        for child in element:
            if child.tag == "p":
                text = text_of(child)
                if text:
                    paragraphs.append({"id": f"{pmcid}_s{len(sections) + 1}_p{len(paragraphs) + 1}",
                                       "subheading": subheading, "text": text})
            elif child.tag == "sec":
                read(child, paragraphs, text_of(child.find("title")) or subheading)
            elif child.tag not in SKIP and child.tag not in ("title", "label"):
                read(child, paragraphs, subheading)  # bullet lists, boxes and quotes

    # Text before the first heading is put in a section of its own.
    body = root.find("body")
    opening = ET.Element("sec")
    opening.extend([c for c in body if c.tag != "sec"])
    for block in [opening] + body.findall("sec"):
        paragraphs = []
        read(block, paragraphs, "")
        if paragraphs:
            sections.append({"heading": text_of(block.find("title")) or "No heading", "paragraphs": paragraphs})
    return sections


def table_grid(table):
    """Turn a table into a full grid. A merged cell is copied into every place that it covers."""
    grid, header_rows = {}, 0
    in_header = {id(tr) for head in table.iter("thead") for tr in head.iter("tr")}
    rows = list(table.iter("tr"))
    for r, tr in enumerate(rows):
        header_rows += id(tr) in in_header
        c = 0
        for cell in tr:
            if cell.tag not in ("td", "th"):
                continue
            while (r, c) in grid:
                c += 1
            wide, tall = int(cell.get("colspan") or 1), int(cell.get("rowspan") or 1)
            for down in range(tall):
                for across in range(wide):
                    grid[(r + down, c + across)] = text_of(cell)
            c += wide
    width = max((c for _, c in grid), default=-1) + 1
    return [[grid.get((r, c), "") for c in range(width)] for r in range(len(rows))], header_rows


def get_tables(root, pmcid):
    tables = []
    for number, wrap in enumerate(root.iter("table-wrap"), start=1):
        table_id, rows = f"{pmcid}_table{number}", []
        for table in wrap.iter("table"):
            grid, header_rows = table_grid(table)
            if not header_rows and grid:
                header_rows = 1  # no marked header, so use the first row
            names = []
            for column in zip(*grid[:header_rows]):  # join headers that sit above each other
                names.append(" / ".join(dict.fromkeys(n for n in column if n)))
            first_cells = [next((("".join(c.itertext())) for c in tr), "") for tr in table.iter("tr")]
            group, group_is_indented = "", None
            for r, row in enumerate(grid[header_rows:], start=header_rows):
                filled = [v for v in row if v]
                if not filled:
                    continue
                if len(row) > 1 and (len(set(row)) == 1 or filled == [row[0]]):
                    group, group_is_indented = row[0], None  # a line such as "Sex" that names the rows below it
                    continue
                # Some tables indent the rows that belong to a group. The group ends when that stops.
                indented = first_cells[r].lstrip("\n")[:1] in ("\xa0", "\u2003", "\u2002", " ")
                if group_is_indented and not indented:
                    group = ""
                group_is_indented = indented
                cells = list(dict.fromkeys(f"{n} = {v}" if n else v for n, v in zip(names, row) if v))
                rows.append({"id": f"{table_id}_row{len(rows) + 1}",
                             "text": "; ".join(([f"[{group}]"] if group else []) + cells)})
        if rows:
            tables.append({"id": table_id, "title": " ".join(
                               filter(None, [text_of(wrap.find("label")), text_of(wrap.find("caption"))])),
                           "rows": rows, "footnotes": text_of(wrap.find("table-wrap-foot"))})
    return tables


def read_paper(root, paper):
    """Build the JSON for one paper."""
    pmcid = paper["pmcid"]
    licence = check_paper(root, pmcid, paper.get("pmid"))
    references = [{"number": n, "text": " ".join(" ".join(ref.itertext()).split())}
                  for n, ref in enumerate(root.iter("ref"), start=1)]
    remove_unwanted(root)
    sections = get_sections(root, pmcid)
    if not sections:
        raise CannotUse("the file has no main text")
    meta = root.find("front/article-meta")
    authors = [f"{text_of(a.find('.//given-names'))} {text_of(a.find('.//surname'))}".strip()
               for a in meta.iter("contrib") if a.get("contrib-type", "author") == "author"]
    return {"pmcid": pmcid, "pmid": paper.get("pmid", ""), "doi": paper.get("doi", ""),
            "link": f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/",
            "title": text_of(meta.find("title-group/article-title")),
            "journal": text_of(root.find("front/journal-meta//journal-title")),
            "year": min((y.text for y in meta.findall("pub-date/year") if y.text), default=""),
            "authors": [a for a in authors if a], "licence": licence,
            "abstract": {"id": f"{pmcid}_abstract", "text": get_abstract(root)},
            "sections": sections, "tables": get_tables(root, pmcid), "references": references}


# ---------- Run Layer 2 ----------

def run_layer2(papers, output_folder, download_folder):
    folder = output_folder / "layer2_papers"
    folder.mkdir()
    done, report = [], []
    for paper in papers:
        pmcid = paper["pmcid"]
        try:
            result = read_paper(download(pmcid, download_folder), paper)
            (folder / f"{pmcid}.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
            done.append(result)
            reason = ""
            pieces = sum(len(s["paragraphs"]) for s in result["sections"])
            rows = sum(len(t["rows"]) for t in result["tables"])
            print(f"   READ     {pmcid}: {pieces} paragraphs, {rows} table rows", flush=True)
        except CannotUse as error:
            reason = str(error)
            print(f"   SKIPPED  {pmcid}: {reason}", flush=True)
        report.append({"pmcid": pmcid, "title": paper["title"], "used": not reason, "why_not": reason})
    (output_folder / "layer2_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"   Read {len(done)} of {len(papers)} papers in full")
    return done
