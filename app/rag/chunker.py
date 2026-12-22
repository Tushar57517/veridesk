import re
from langchain_text_splitters import RecursiveCharacterTextSplitter


_TEXT_SPLITTER = RecursiveCharacterTextSplitter(
    chunk_size=1800,
    chunk_overlap=200,
    separators=["\n\n", "\n", ". ", " "],
)


def _split_large_table(md_table: str, max_chars: int = 1500) -> list[str]:
    if len(md_table) <= max_chars:
        return [md_table]
    lines = md_table.splitlines()
    if len(lines) < 3:
        return [md_table]
    header = lines[:2]
    body = lines[2:]
    chunks, buf = [], []
    for row in body:
        if len("\n".join(header + buf + [row])) > max_chars and buf:
            chunks.append("\n".join(header + buf))
            buf = [row]
        else:
            buf.append(row)
    if buf:
        chunks.append("\n".join(header + buf))
    return chunks


def chunk_blocks(blocks: list[dict], doc_slug: str, filename: str, doc_type: str, version: int) -> list[dict]:
    raw_chunks: list[tuple[str, str]] = []

    if doc_type == "past_rfp":
        full_text = "\n\n".join(b["text"] for b in blocks if b["type"] != "heading")
        qa_pairs = re.split(r"(?=(?:^|\n)(?:Q:|Question:))", full_text, flags=re.IGNORECASE)
        for pair in qa_pairs:
            cleaned = pair.strip()
            if cleaned:
                raw_chunks.append(("Past RFP Q&A", cleaned))
    else:
        buf_text: list[str] = []
        buf_section = "General"

        def flush_buf():
            if not buf_text:
                return
            joined = "\n\n".join(buf_text).strip()
            if len(joined) <= 1800:
                raw_chunks.append((buf_section, joined))
            else:
                for piece in _TEXT_SPLITTER.split_text(joined):
                    raw_chunks.append((buf_section, piece))
            buf_text.clear()

        for b in blocks:
            if b["type"] == "heading":
                flush_buf()
                buf_section = b["section_path"]
            elif b["type"] == "table":
                flush_buf()
                for t_chunk in _split_large_table(b["text"]):
                    raw_chunks.append((b["section_path"], t_chunk))
            else:
                if b["section_path"] != buf_section and buf_text:
                    flush_buf()
                buf_section = b["section_path"]
                buf_text.append(b["text"])
        flush_buf()

    results = []
    for idx, (section_path, text) in enumerate(raw_chunks, start=1):
        enriched = f"[{filename} | {section_path}]\n{text}"
        results.append({
            "chunk_id": f"{doc_slug}_v{version}_c{idx:03d}",
            "section_path": section_path,
            "content": enriched,
        })
    return results