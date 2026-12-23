"""Layer 2: download each paper and cut it into small pieces.

Every piece gets its own ID, so a claim can be traced back to it:
    abstract     PMC123_abstract
    paragraph    PMC123_s3_p2         section 3, paragraph 2
    table row    PMC123_table1_row4

Figures, captions and sections such as funding are left out.
"""
import json
import re
import time
import xml.etree.ElementTree as ET

import requests

EUROPE_PMC_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/{}/fullTextXML"
NCBI_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"

# Headings of sections that are not science. The sign ^ means "starts with".
NOT_SCIENCE_HEADINGS = [
    r"acknowledg", r"^funding", r"financial support", r"conflicts? of interest",
    r"competing (financial )?interest", r"disclosure", r"^declarations?", r"authors?.{0,3} contribution",
    r"contribution statement", r"contributor info", r"(data|code|materials?) availability",
    r"availability of (data|code|materials?)", r"associated data", r"^footnotes?", r"^abbreviations?",
    r"^ethic", r"review board", r"informed consent", r"consent (for|to) (publication|participate)",
    r"supplementa(ry|l) (material|info|data|file)", r"supporting info", r"^online content", r"^peer review",
    r"publisher.s note", r"generative ai", r"^additional info", r"reporting summary", r"^references?\b"]
NOT_SCIENCE_LABELS = ["associated-data", "ref-list", "supplementary-material", "fn-group", "contrib-info",
                      "ack", "COI-statement", "glossary", "app"]

OPEN_ACCESS_WORDS = r"creative\s?commons|open[- ]access|\bCC[- ]BY|\bCC0\b"
SKIP = ["fig", "fig-group", "table-wrap", "table-wrap-group", "supplementary-material", "tex-math"]
NEEDS_SPACE = ["title", "p", "sec", "list-item", "label", "td", "th", "break", "disp-formula"]
INDENT_SPACES = ["\xa0", "\u2003", "\u2002", " "]


class CannotUse(Exception):
    """Raised when a paper cannot be used. The message says why."""


# Download

def from_europe_pmc(pmcid):
    reply = requests.get(EUROPE_PMC_URL.format(pmcid), timeout=30)
    reply.raise_for_status()
    return ET.fromstring(reply.content)


def from_ncbi(pmcid):
    number = pmcid.replace("PMC", "")
    reply = requests.get(NCBI_URL, params={"db": "pmc", "id": number, "retmode": "xml"}, timeout=30)
    reply.raise_for_status()
    root = ET.fromstring(reply.content)
    if root.tag == "article":
        return root
    return root.find("article")


def download(pmcid, folder):
    """Get the paper as XML. Use the saved copy if there is one."""
    file = folder / f"{pmcid}.xml"
    if file.exists():
        return ET.parse(file).getroot()
    for attempt in range(2):
        for get_paper in [from_europe_pmc, from_ncbi]:
            try:
                root = get_paper(pmcid)
            except (requests.RequestException, ET.ParseError):
                continue
            if root is not None and root.find("body") is not None:
                folder.mkdir(parents=True, exist_ok=True)
                file.write_bytes(ET.tostring(root, encoding="utf-8"))
                time.sleep(0.5)
                return root
        time.sleep(2)
    raise CannotUse("full text could not be downloaded from Europe PMC or NCBI")


# Text

def is_raised_citation(element):
    """True for a small raised citation number, such as the 12 in SHANK3(12)."""
    has_citation = False
    for link in element.iter("xref"):
        if link.get("ref-type") == "bibr":
            has_citation = True
    if not has_citation:
        return False
    if element.tag == "sup":
        return True
    return element.tag == "xref" and element.find(".//sup") is not None


def collect_text(element, parts):
    """Add the text of an element, and of everything inside it, to the list called parts."""
    if not isinstance(element.tag, str) or element.tag in SKIP:
        return
    if is_raised_citation(element):
        number = "".join(element.itertext()).strip(" []")
        parts.append(f" [{number}] ")
        return
    if element.tag in NEEDS_SPACE:
        parts.append(" ")
    parts.append(element.text or "")
    for child in element:
        collect_text(child, parts)
        parts.append(child.tail or "")
    if element.tag in NEEDS_SPACE:
        parts.append(" ")


def text_of(element):
    """Return clean text. Citations become [12], so SHANK3 never turns into SHANK312."""
    if element is None:
        return ""
    parts = []
    collect_text(element, parts)
    text = " ".join("".join(parts).split())
    return re.sub(r"\] ([.,;:)])", r"]\1", text)


def raw_text(element):
    return " ".join(" ".join(element.itertext()).split())


def without_repeats(values):
    """Remove empty and repeated values. Keep the order."""
    result = []
    for value in values:
        if value and value not in result:
            result.append(value)
    return result


# Checks

def check_paper(root, pmcid, pmid):
    """Check that this is the right paper and that it is open access. Return the licence."""
    ids = {}
    for article_id in root.findall("front/article-meta/article-id"):
        ids[article_id.get("pub-id-type")] = (article_id.text or "").strip()
    found = ids.get("pmcid") or ids.get("pmc") or ""
    if found and found.replace("PMC", "") != pmcid.replace("PMC", ""):
        raise CannotUse(f"the website sent a different paper ({found})")
    if pmid and ids.get("pmid") and ids["pmid"] != pmid:
        raise CannotUse(f"this PMCID belongs to a different paper (PMID {ids['pmid']})")

    licence = ""
    permissions = root.find("front/article-meta/permissions")
    if permissions is not None:
        licence = raw_text(permissions)
    marked_open = False
    for label in root.iter("custom-meta"):
        if label.findtext("meta-name") == "pmc-prop-open-access":
            marked_open = label.findtext("meta-value") == "yes"
    if marked_open or re.search(OPEN_ACCESS_WORDS, licence, re.I):
        return licence or "Marked as open access by PMC"
    raise CannotUse("no open access licence found")


def is_unwanted(element):
    if element.tag in ["sub-article", "response", "glossary"]:
        return True
    if element.tag != "sec":
        return False
    if element.get("sec-type") in NOT_SCIENCE_LABELS:
        return True
    heading = text_of(element.find("title"))
    for pattern in NOT_SCIENCE_HEADINGS:
        if re.search(pattern, heading, re.I):
            return True
    return False


def remove_unwanted(root):
    """Delete reviewer reports and sections that are not science."""
    for parent in list(root.iter()):
        for child in list(parent):
            if is_unwanted(child):
                parent.remove(child)


# Abstract and paragraphs

def get_abstract(root):
    for abstract in root.findall("front/article-meta/abstract"):
        # Picture abstracts and one-line abstracts have a type. The main abstract does not.
        if not abstract.get("abstract-type"):
            return re.sub(r"^abstract\s+", "", text_of(abstract), flags=re.I)
    return ""


def read_paragraphs(element, section_id, subheading, paragraphs):
    """Find every paragraph in a section, also inside its smaller sections and lists."""
    for child in element:
        if child.tag == "p":
            text = text_of(child)
            if text:
                paragraph_id = f"{section_id}_p{len(paragraphs) + 1}"
                paragraphs.append({"id": paragraph_id, "subheading": subheading, "text": text})
        elif child.tag == "sec":
            new_subheading = text_of(child.find("title")) or subheading
            read_paragraphs(child, section_id, new_subheading, paragraphs)
        elif child.tag not in SKIP and child.tag not in ["title", "label"]:
            read_paragraphs(child, section_id, subheading, paragraphs)


def get_sections(root, pmcid):
    body = root.find("body")

    # Text before the first heading goes into a section of its own.
    opening = ET.Element("sec")
    for child in body:
        if child.tag != "sec":
            opening.append(child)

    sections = []
    for section in [opening] + body.findall("sec"):
        section_id = f"{pmcid}_s{len(sections) + 1}"
        paragraphs = []
        read_paragraphs(section, section_id, "", paragraphs)
        if paragraphs:
            heading = text_of(section.find("title")) or "No heading"
            sections.append({"heading": heading, "paragraphs": paragraphs})
    return sections


# Tables

def table_grid(table):
    """Turn a table into rows of equal length. A merged cell is copied into every place it covers."""
    rows = list(table.iter("tr"))
    grid = {}
    width = 0
    for row_number, row in enumerate(rows):
        column = 0
        for cell in row:
            if cell.tag not in ["td", "th"]:
                continue
            while (row_number, column) in grid:
                column += 1
            columns_covered = int(cell.get("colspan") or 1)
            rows_covered = int(cell.get("rowspan") or 1)
            text = text_of(cell)
            for down in range(rows_covered):
                for across in range(columns_covered):
                    grid[(row_number + down, column + across)] = text
            column += columns_covered
            width = max(width, column)

    full_rows = []
    for row_number in range(len(rows)):
        full_rows.append([grid.get((row_number, column), "") for column in range(width)])
    return full_rows


def count_header_rows(table):
    count = 0
    for head in table.iter("thead"):
        count += len(list(head.iter("tr")))
    return count or 1


def column_names(header):
    """Join the headers that sit above each other, for example "Mice / Age"."""
    names = []
    for column in range(len(header[0])):
        parts = [row[column] for row in header]
        names.append(" / ".join(without_repeats(parts)))
    return names


def is_indented(row):
    """Some tables indent the rows that belong to a group."""
    if len(row) == 0:
        return False
    first_text = "".join(row[0].itertext()).lstrip("\n")
    return first_text[:1] in INDENT_SPACES


def is_group_row(values):
    """True for a line such as "Sex" that only names the rows below it."""
    filled = [value for value in values if value]
    if len(values) < 2:
        return False
    return len(set(values)) == 1 or filled == [values[0]]


def read_table_rows(table):
    """Return one text for each table row, with the column name next to every value."""
    grid = table_grid(table)
    if not grid:
        return []
    header_rows = count_header_rows(table)
    names = column_names(grid[:header_rows])
    xml_rows = list(table.iter("tr"))

    texts = []
    group = ""
    group_is_indented = None
    for row_number in range(header_rows, len(grid)):
        values = grid[row_number]
        if not any(values):
            continue
        if is_group_row(values):
            group = values[0]
            group_is_indented = None
            continue

        # The group ends when the rows stop being indented.
        indented = is_indented(xml_rows[row_number])
        if group_is_indented and not indented:
            group = ""
        group_is_indented = indented

        cells = []
        for name, value in zip(names, values):
            if value and name:
                cells.append(f"{name} = {value}")
            elif value:
                cells.append(value)
        cells = without_repeats(cells)
        if group:
            cells.insert(0, f"[{group}]")
        texts.append("; ".join(cells))
    return texts


def get_tables(root, pmcid):
    tables = []
    for number, wrap in enumerate(root.iter("table-wrap"), start=1):
        table_id = f"{pmcid}_table{number}"
        rows = []
        for table in wrap.iter("table"):
            for text in read_table_rows(table):
                rows.append({"id": f"{table_id}_row{len(rows) + 1}", "text": text})
        if rows:
            title = text_of(wrap.find("label")) + " " + text_of(wrap.find("caption"))
            tables.append({"id": table_id, "title": title.strip(), "rows": rows,
                           "footnotes": text_of(wrap.find("table-wrap-foot"))})
    return tables


# One paper

def get_authors(meta):
    authors = []
    for person in meta.iter("contrib"):
        if person.get("contrib-type", "author") == "author":
            name = text_of(person.find(".//given-names")) + " " + text_of(person.find(".//surname"))
            if name.strip():
                authors.append(name.strip())
    return authors


def get_year(meta):
    """A paper can have an online year and a print year. Use the first one."""
    years = [year.text for year in meta.findall("pub-date/year") if year.text]
    if years:
        return min(years)
    return ""


def read_paper(root, paper):
    pmcid = paper["pmcid"]
    licence = check_paper(root, pmcid, paper.get("pmid"))
    references = []
    for number, reference in enumerate(root.iter("ref"), start=1):
        references.append({"number": number, "text": raw_text(reference)})

    remove_unwanted(root)
    sections = get_sections(root, pmcid)
    if not sections:
        raise CannotUse("the file has no main text")

    meta = root.find("front/article-meta")
    return {"pmcid": pmcid, "pmid": paper.get("pmid", ""), "doi": paper.get("doi", ""),
            "link": f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/",
            "title": text_of(meta.find("title-group/article-title")),
            "journal": text_of(root.find("front/journal-meta//journal-title")),
            "year": get_year(meta), "authors": get_authors(meta), "licence": licence,
            "abstract": {"id": f"{pmcid}_abstract", "text": get_abstract(root)},
            "sections": sections, "tables": get_tables(root, pmcid), "references": references}


def run_layer2(papers, output_folder, download_folder):
    folder = output_folder / "layer2_papers"
    folder.mkdir()
    done = []
    report = []
    for paper in papers:
        pmcid = paper["pmcid"]
        reason = ""
        try:
            result = read_paper(download(pmcid, download_folder), paper)
            text = json.dumps(result, indent=2, ensure_ascii=False)
            (folder / f"{pmcid}.json").write_text(text, encoding="utf-8")
            done.append(result)
            paragraphs = sum([len(section["paragraphs"]) for section in result["sections"]])
            rows = sum([len(table["rows"]) for table in result["tables"]])
            print(f"   READ     {pmcid}: {paragraphs} paragraphs, {rows} table rows", flush=True)
        except CannotUse as error:
            reason = str(error)
            print(f"   SKIPPED  {pmcid}: {reason}", flush=True)
        report.append({"pmcid": pmcid, "title": paper["title"], "used": not reason, "why_not": reason})

    text = json.dumps(report, indent=2, ensure_ascii=False)
    (output_folder / "layer2_report.json").write_text(text, encoding="utf-8")
    print(f"   Read {len(done)} of {len(papers)} papers in full")
    return done
