"""Upload validation and document parsing into heading-aware sections."""

import csv
import io
import re
import unicodedata
import zipfile
from dataclasses import dataclass
from html.parser import HTMLParser

from app.models.enums import DocumentType

EXTENSIONS = {
    ".pdf": DocumentType.PDF,
    ".docx": DocumentType.DOCX,
    ".txt": DocumentType.TXT,
    ".csv": DocumentType.CSV,
    ".md": DocumentType.MARKDOWN,
    ".markdown": DocumentType.MARKDOWN,
    ".html": DocumentType.HTML,
    ".htm": DocumentType.HTML,
}
MIME = {
    DocumentType.PDF: "application/pdf",
    DocumentType.DOCX: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    DocumentType.TXT: "text/plain",
    DocumentType.CSV: "text/csv",
    DocumentType.MARKDOWN: "text/markdown",
    DocumentType.HTML: "text/html",
    DocumentType.FAQ: "text/plain",
}


class UploadRejected(ValueError):
    pass


@dataclass
class Section:
    heading_path: str
    text: str


def detect_type(filename: str, data: bytes, max_bytes: int) -> DocumentType:
    """Validate by extension AND content signature; never trust the client's MIME type."""
    if not data:
        raise UploadRejected("The file is empty")
    if len(data) > max_bytes:
        raise UploadRejected(f"File is larger than {max_bytes // (1024 * 1024)} MB")
    name = filename.lower().strip()
    ext = next((e for e in EXTENSIONS if name.endswith(e)), None)
    if ext is None:
        raise UploadRejected("Unsupported file type. Use PDF, DOCX, TXT, CSV, Markdown or HTML")
    dtype = EXTENSIONS[ext]
    if dtype == DocumentType.PDF and not data.startswith(b"%PDF-"):
        raise UploadRejected("File content is not a PDF")
    if dtype == DocumentType.DOCX:
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if "word/document.xml" not in z.namelist():
                    raise UploadRejected("File content is not a Word document")
                if sum(i.file_size for i in z.infolist()) > max_bytes * 20:
                    raise UploadRejected("Document expands to an unsafe size")
        except zipfile.BadZipFile:
            raise UploadRejected("File content is not a Word document") from None
    if dtype in (DocumentType.TXT, DocumentType.CSV, DocumentType.MARKDOWN, DocumentType.HTML):
        if b"\x00" in data[:4096]:
            raise UploadRejected("Text file contains binary data")
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            try:
                data.decode("latin-1")
            except UnicodeDecodeError:
                raise UploadRejected("Text file is not valid UTF-8") from None
    return dtype


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def clean_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("­", "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t ]+", " ", text)
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)  # de-hyphenate PDF line breaks
    text = re.sub(r"\n{3,}", "\n\n", text)
    return "\n".join(line.strip() for line in text.split("\n")).strip()


def _markdown_sections(text: str, title: str) -> list[Section]:
    sections: list[Section] = []
    path: list[str] = []
    buf: list[str] = []

    def flush():
        body = clean_text("\n".join(buf))
        if body:
            sections.append(Section(" > ".join([title, *path]) if path else title, body))
        buf.clear()

    for line in text.split("\n"):
        m = re.match(r"^(#{1,6})\s+(.*?)\s*#*$", line)
        if m:
            flush()
            level = len(m.group(1))
            path[:] = path[: level - 1] + [m.group(2).strip()]
        else:
            line = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", line)
            line = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", line)
            line = re.sub(r"(\*\*|__|`)", "", line)
            buf.append(line)
    flush()
    return sections


class _HTMLText(HTMLParser):
    BLOCK = {
        "p",
        "div",
        "li",
        "tr",
        "br",
        "section",
        "article",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "table",
        "ul",
        "ol",
    }
    SKIP = {"script", "style", "noscript", "template", "svg", "head"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.out.append("\n" + "#" * int(tag[1]) + " ")
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def parse_document(dtype: DocumentType, data: bytes, title: str) -> list[Section]:
    if dtype == DocumentType.PDF:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise UploadRejected("Encrypted PDFs are not supported")
        pages = []
        for i, page in enumerate(reader.pages, start=1):
            text = clean_text(page.extract_text() or "")
            if text:
                pages.append(Section(f"{title} > Page {i}", text))
        if not pages:
            raise UploadRejected("No extractable text in this PDF (scanned PDFs need OCR)")
        return pages
    if dtype == DocumentType.DOCX:
        import docx

        d = docx.Document(io.BytesIO(data))
        lines = []
        for p in d.paragraphs:
            style = (p.style.name or "").lower() if p.style is not None else ""
            m = re.match(r"heading (\d)", style)
            lines.append(("#" * int(m.group(1)) + " " + p.text) if m and p.text.strip() else p.text)
        for table in d.tables:
            for row in table.rows:
                lines.append(" | ".join(c.text.strip() for c in row.cells))
        return _markdown_sections("\n".join(lines), title)
    text = _decode(data)
    if dtype == DocumentType.MARKDOWN:
        return _markdown_sections(text, title)
    if dtype == DocumentType.HTML:
        parser = _HTMLText()
        parser.feed(text)
        return _markdown_sections("".join(parser.out), title)
    if dtype == DocumentType.CSV:
        reader = csv.reader(io.StringIO(text))
        rows = [r for r in reader if any(c.strip() for c in r)]
        if not rows:
            return []
        header, body = rows[0], rows[1:]
        # One self-describing line per row keeps each fact retrievable on its own.
        lines = [
            "; ".join(f"{h.strip()}: {v.strip()}" for h, v in zip(header, r, strict=False) if v.strip()) for r in body
        ]
        return [Section(title, "\n".join(lines))]
    if dtype == DocumentType.FAQ:
        return faq_sections(text, title)
    return [Section(title, clean_text(text))]


def faq_sections(text: str, title: str) -> list[Section]:
    """Manual FAQs: 'Q: ... / A: ...' pairs become one section each, so each answer is retrieved whole."""
    pairs = re.split(r"(?im)^\s*q[:.)]\s*", text)
    out = []
    for block in pairs:
        if not block.strip():
            continue
        parts = re.split(r"(?im)^\s*a[:.)]\s*", block, maxsplit=1)
        if len(parts) == 2:
            q, a = clean_text(parts[0]), clean_text(parts[1])
            out.append(Section(f"{title} > {q[:120]}", f"Q: {q}\nA: {a}"))
        else:
            out.append(Section(title, clean_text(block)))
    return out or [Section(title, clean_text(text))]
