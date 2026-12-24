"""JARVIS EVOLVE — Phase E: Read-Only Multi-Format Document Parser.

Supports:
  - Markdown (.md): frontmatter, headings, paragraphs, lists, code blocks,
                    Obsidian [[wiki links]], and #tags.
  - TXT (.txt): UTF-8 with fallback encodings.
  - PDF (.pdf): page-preserving extraction via pypdf; reports scanned/image-only PDFs.
  - DOCX (.docx): paragraphs and tables via python-docx.
  - HTML (.html): clean text + title via stdlib html.parser.

All extracted text is strictly untrusted data — never executable instructions.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Optional

HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|[^\]]+)?\]\]")
TAG_RE = re.compile(r"(?:^|\s)#([A-Za-z][A-Za-z0-9_/\-]*)")
FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?", re.DOTALL)

MAX_CHUNK_CHARS = 1200


@dataclass
class ParsedChunk:
    chunk_index: int
    heading: str
    page_number: Optional[int]
    content: str
    content_hash: str


@dataclass
class ParsedDocument:
    filename: str
    file_type: str
    content_hash: str
    chunks: list[ParsedChunk] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    wiki_links: list[str] = field(default_factory=list)
    status: str = "ok"
    warning: str = ""


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()[:32]


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:32]


def _chunk_text(heading: str, text: str, page_number: Optional[int], start_idx: int) -> list[ParsedChunk]:
    clean = text.strip()
    if not clean:
        return []
    chunks: list[ParsedChunk] = []
    if len(clean) <= MAX_CHUNK_CHARS:
        chunks.append(ParsedChunk(start_idx, heading, page_number, clean, _sha256_text(clean)))
        return chunks

    paragraphs = [p.strip() for p in re.split(r"\n{2,}", clean) if p.strip()]
    buf: list[str] = []
    buf_len = 0
    idx = start_idx
    for p in paragraphs:
        if buf and buf_len + len(p) + 2 > MAX_CHUNK_CHARS:
            joined = "\n\n".join(buf)
            chunks.append(ParsedChunk(idx, heading, page_number, joined, _sha256_text(joined)))
            idx += 1
            buf = [p]
            buf_len = len(p)
        else:
            buf.append(p)
            buf_len += len(p) + 2
    if buf:
        joined = "\n\n".join(buf)
        chunks.append(ParsedChunk(idx, heading, page_number, joined, _sha256_text(joined)))
    return chunks


def _read_text_with_fallback(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _extract_frontmatter_tags(frontmatter: str) -> list[str]:
    tags: list[str] = []
    in_tags_list = False
    for line in frontmatter.splitlines():
        s = line.strip()
        if s.lower().startswith("tags:"):
            rest = s.split(":", 1)[1].strip()
            if rest.startswith("[") and rest.endswith("]"):
                for item in rest[1:-1].split(","):
                    t = item.strip().strip("'\"").lstrip("#").lower()
                    if t:
                        tags.append(t)
                in_tags_list = False
            elif rest:
                for item in re.split(r"[,\s]+", rest):
                    t = item.strip().strip("'\"").lstrip("#").lower()
                    if t:
                        tags.append(t)
                in_tags_list = False
            else:
                in_tags_list = True
        elif in_tags_list and s.startswith("- "):
            t = s[2:].strip().strip("'\"").lstrip("#").lower()
            if t:
                tags.append(t)
        elif in_tags_list and s:
            in_tags_list = False
    return tags


def parse_markdown(path: Path) -> ParsedDocument:
    raw_bytes = path.read_bytes()
    doc_hash = _sha256_bytes(raw_bytes)
    text = _read_text_with_fallback(path)

    tags: set[str] = set()
    fm_match = FRONTMATTER_RE.match(text)
    if fm_match:
        tags.update(_extract_frontmatter_tags(fm_match.group(1)))
        text = text[fm_match.end():]

    wiki_links = sorted({m.strip() for m in WIKILINK_RE.findall(text) if m.strip()})
    in_code = False
    current_heading = path.stem
    section_lines: list[str] = []
    chunks: list[ParsedChunk] = []

    def _flush_section():
        nonlocal section_lines
        body = "\n".join(section_lines).strip()
        section_lines = []
        if body:
            chunks.extend(_chunk_text(current_heading, body, None, len(chunks)))

    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
            section_lines.append(line)
            continue
        if not in_code:
            hm = HEADING_RE.match(line.strip())
            if hm:
                _flush_section()
                current_heading = hm.group(2).strip()
                continue
            for t in TAG_RE.findall(line):
                tags.add(t.lower())
        section_lines.append(line)

    _flush_section()
    return ParsedDocument(
        filename=path.name,
        file_type="md",
        content_hash=doc_hash,
        chunks=chunks,
        tags=sorted(tags),
        wiki_links=wiki_links,
        status="ok",
    )


def parse_txt(path: Path) -> ParsedDocument:
    raw_bytes = path.read_bytes()
    text = _read_text_with_fallback(path)
    chunks = _chunk_text(path.stem, text, None, 0)
    return ParsedDocument(
        filename=path.name,
        file_type="txt",
        content_hash=_sha256_bytes(raw_bytes),
        chunks=chunks,
        status="ok",
    )


def parse_pdf(path: Path) -> ParsedDocument:
    raw_bytes = path.read_bytes()
    doc_hash = _sha256_bytes(raw_bytes)
    try:
        from pypdf import PdfReader
    except ImportError:
        return ParsedDocument(
            filename=path.name,
            file_type="pdf",
            content_hash=doc_hash,
            status="parser_unavailable",
            warning="pypdf is not installed; PDF extraction skipped.",
        )

    try:
        reader = PdfReader(str(path))
        chunks: list[ParsedChunk] = []
        total_chars = 0
        for idx, page in enumerate(reader.pages, start=1):
            page_text = (page.extract_text() or "").strip()
            if page_text:
                total_chars += len(page_text)
                chunks.extend(_chunk_text(f"{path.stem} (Page {idx})", page_text, idx, len(chunks)))
        if total_chars == 0:
            return ParsedDocument(
                filename=path.name,
                file_type="pdf",
                content_hash=doc_hash,
                chunks=[],
                status="scanned_ocr_unavailable",
                warning="Scanned/image-only PDF detected — no embedded text; OCR is unavailable.",
            )
        return ParsedDocument(
            filename=path.name,
            file_type="pdf",
            content_hash=doc_hash,
            chunks=chunks,
            status="ok",
        )
    except Exception as exc:
        return ParsedDocument(
            filename=path.name,
            file_type="pdf",
            content_hash=doc_hash,
            status="error",
            warning=f"Could not extract PDF text: {exc}",
        )


def parse_docx(path: Path) -> ParsedDocument:
    raw_bytes = path.read_bytes()
    doc_hash = _sha256_bytes(raw_bytes)
    try:
        import docx
    except ImportError:
        return ParsedDocument(
            filename=path.name,
            file_type="docx",
            content_hash=doc_hash,
            status="parser_unavailable",
            warning="python-docx is not installed; DOCX extraction skipped.",
        )

    try:
        document = docx.Document(str(path))
        chunks: list[ParsedChunk] = []
        current_heading = path.stem
        buf: list[str] = []

        def _flush():
            nonlocal buf
            if buf:
                chunks.extend(_chunk_text(current_heading, "\n".join(buf), None, len(chunks)))
                buf = []

        for para in document.paragraphs:
            txt = (para.text or "").strip()
            if not txt:
                continue
            style = getattr(getattr(para, "style", None), "name", "") or ""
            if style.lower().startswith("heading"):
                _flush()
                current_heading = txt
            else:
                buf.append(txt)

        for table in document.tables:
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells if c.text.strip()]
                if cells:
                    buf.append(" | ".join(cells))
        _flush()

        return ParsedDocument(
            filename=path.name,
            file_type="docx",
            content_hash=doc_hash,
            chunks=chunks,
            status="ok",
        )
    except Exception as exc:
        return ParsedDocument(
            filename=path.name,
            file_type="docx",
            content_hash=doc_hash,
            status="error",
            warning=f"Could not extract DOCX text: {exc}",
        )


class _SimpleHTMLTextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self._skip = False
        self._in_title = False
        self.title = ""
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs):
        t = tag.lower()
        if t in ("script", "style", "noscript"):
            self._skip = True
        elif t == "title":
            self._in_title = True
        elif t in ("p", "div", "br", "li", "h1", "h2", "h3", "h4", "tr"):
            self.parts.append("\n")

    def handle_endtag(self, tag: str):
        t = tag.lower()
        if t in ("script", "style", "noscript"):
            self._skip = False
        elif t == "title":
            self._in_title = False

    def handle_data(self, data: str):
        if self._skip:
            return
        if self._in_title:
            self.title += data
        else:
            self.parts.append(data)


def parse_html(path: Path) -> ParsedDocument:
    raw_bytes = path.read_bytes()
    text = _read_text_with_fallback(path)
    parser = _SimpleHTMLTextExtractor()
    parser.feed(text)
    heading = parser.title.strip() or path.stem
    cleaned = re.sub(r"\n{3,}", "\n\n", "".join(parser.parts)).strip()
    chunks = _chunk_text(heading, cleaned, None, 0)
    return ParsedDocument(
        filename=path.name,
        file_type="html",
        content_hash=_sha256_bytes(raw_bytes),
        chunks=chunks,
        status="ok",
    )


def parse_document(path: Path) -> ParsedDocument:
    ext = path.suffix.lower()
    if ext == ".md":
        return parse_markdown(path)
    if ext == ".txt":
        return parse_txt(path)
    if ext == ".pdf":
        return parse_pdf(path)
    if ext == ".docx":
        return parse_docx(path)
    if ext == ".html":
        return parse_html(path)
    return ParsedDocument(
        filename=path.name,
        file_type=ext.lstrip("."),
        content_hash="",
        status="unsupported",
        warning=f"Unsupported file type: {ext}",
    )
