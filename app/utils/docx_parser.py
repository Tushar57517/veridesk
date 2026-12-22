from pathlib import Path
from docx import Document
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph


def _table_to_markdown(table: Table) -> str:
    rows = []
    for row in table.rows:
        cells = [cell.text.replace("\n", " ").strip() for cell in row.cells]
        rows.append("| " + " | ".join(cells) + " |")
    if len(rows) >= 1:
        col_count = len(table.rows[0].cells)
        sep = "| " + " | ".join(["---"] * col_count) + " |"
        rows.insert(1, sep)
    return "\n".join(rows)


def parse_docx_blocks(path: str | Path) -> list[dict]:
    """Read a .docx in reading order returning heading/paragraph/table blocks."""
    doc = Document(str(path))
    blocks: list[dict] = []
    heading_stack: list[str] = []

    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            p = Paragraph(child, doc)
            text = p.text.strip()
            if not text:
                continue
            style = (p.style.name or "").lower()
            if style.startswith("heading"):
                level_str = style.replace("heading", "").strip()
                level = int(level_str) if level_str.isdigit() else 1
                heading_stack = heading_stack[: level - 1] + [text]
                blocks.append({"type": "heading", "level": level, "text": text, "section_path": " > ".join(heading_stack)})
            else:
                blocks.append({"type": "paragraph", "text": text, "section_path": " > ".join(heading_stack) or "General"})
        elif isinstance(child, CT_Tbl):
            t = Table(child, doc)
            md = _table_to_markdown(t)
            if md.strip():
                blocks.append({"type": "table", "text": md, "section_path": " > ".join(heading_stack) or "General"})
    return blocks


def parse_docx_to_markdown(path: str | Path) -> str:
    blocks = parse_docx_blocks(path)
    out = []
    for b in blocks:
        if b["type"] == "heading":
            out.append(f"{'#' * b['level']} {b['text']}")
        else:
            out.append(b["text"])
    return "\n\n".join(out)