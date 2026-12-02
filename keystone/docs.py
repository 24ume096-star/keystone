"""Document layer: load PDF / DOCX / TXT / MD into page+line addressed text so every
finding can cite the exact page and line it came from."""
from __future__ import annotations

import csv
import hashlib
import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

from .schemas import Citation, DocumentRef

_WS = re.compile(r"\s+")


PAGE_FURNITURE = re.compile(r"^\s*(?:page\s+\d+(?:\s+of\s+\d+)?|\d+\s*/\s*\d+|-\s*\d+\s*-)\s*$", re.I)


def is_furniture(text: str) -> bool:
    """Page numbers and similar running footers that should not join a spec item or bid clause."""
    return bool(PAGE_FURNITURE.match(text))


def norm(text: str) -> str:
    """Normalize for matching: unify dashes/quotes, collapse whitespace, lowercase."""
    text = (
        text.replace("–", "-").replace("—", "-").replace("−", "-")
        .replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
        .replace(" ", " ").replace("Ø", "ph").replace("ø", "ph")
    )
    return _WS.sub(" ", text).strip().lower()


@dataclass
class Line:
    idx: int  # global index
    page: int
    line_no: int  # 1-based within page
    text: str

    @property
    def locator(self) -> str:
        return f"p.{self.page} L{self.line_no}"


@dataclass
class Document:
    doc_id: str
    lines: list[Line] = field(default_factory=list)
    path: Optional[str] = None
    kind: str = "text"

    # ------------------------------------------------------------------ construction
    @classmethod
    def from_pages(cls, doc_id: str, pages: list[str], path: str | None = None, kind: str = "text") -> "Document":
        doc = cls(doc_id=doc_id, path=path, kind=kind)
        idx = 0
        for p, page_text in enumerate(pages, start=1):
            for n, raw in enumerate(page_text.splitlines(), start=1):
                doc.lines.append(Line(idx=idx, page=p, line_no=n, text=raw.rstrip()))
                idx += 1
        return doc

    @property
    def text(self) -> str:
        return "\n".join(l.text for l in self.lines)

    def nonblank(self) -> list[Line]:
        return [l for l in self.lines if l.text.strip()]

    # ------------------------------------------------------------------ citations
    def cite(self, first: Line, last: Line | None = None, quote: str | None = None) -> Citation:
        last = last or first
        span = [l for l in self.lines if first.idx <= l.idx <= last.idx]
        q = quote if quote is not None else " ".join(l.text.strip() for l in span if l.text.strip())
        loc = first.locator if first.idx == last.idx else f"{first.locator}-{('L' + str(last.line_no)) if last.page == first.page else last.locator}"
        return Citation(
            doc_id=self.doc_id, quote=q.strip(), page=first.page, line_start=first.line_no,
            line_end=last.line_no, locator=loc, verified=True,
        )

    def find(self, quote: str) -> Optional[Line]:
        q = norm(quote)
        if not q:
            return None
        for l in self.lines:
            if q in norm(l.text):
                return l
        return None


def _doc_id_for(path: Path) -> str:
    return path.name


def _load_pdf(path: Path) -> list[str]:
    import pdfplumber

    pages: list[str] = []
    with pdfplumber.open(str(path)) as pdf:
        for page in pdf.pages:
            pages.append(page.extract_text(x_tolerance=1.5, y_tolerance=3) or "")
    return pages


def _load_docx(path: Path) -> list[str]:
    import docx  # python-docx

    d = docx.Document(str(path))
    parts = [p.text for p in d.paragraphs]
    for table in d.tables:
        for row in table.rows:
            parts.append(" | ".join(c.text.strip() for c in row.cells))
    return ["\n".join(parts)]


def load_document(ref: DocumentRef | str | Path, doc_id: str | None = None) -> Document:
    """Load a document from a DocumentRef, a path, or (if it isn't a path) raw text."""
    if isinstance(ref, (str, Path)):
        p = Path(ref)
        if isinstance(ref, Path) or (len(str(ref)) < 1024 and "\n" not in str(ref) and p.exists()):
            ref = DocumentRef(path=str(p), doc_id=doc_id)
        else:
            ref = DocumentRef(text=str(ref), doc_id=doc_id)
    if ref.path:
        path = Path(ref.path)
        if not path.exists():
            raise FileNotFoundError(f"Document not found: {path}")
        did = ref.doc_id or doc_id or _doc_id_for(path)
        suffix = path.suffix.lower()
        if suffix == ".pdf":
            return Document.from_pages(did, _load_pdf(path), str(path), "pdf")
        if suffix == ".docx":
            return Document.from_pages(did, _load_docx(path), str(path), "docx")
        raw = path.read_text(encoding="utf-8", errors="replace")
        return Document.from_pages(did, raw.split("\f"), str(path), suffix.lstrip(".") or "text")
    if ref.text is not None:
        did = ref.doc_id or doc_id or ("inline-" + hashlib.sha1(ref.text.encode()).hexdigest()[:8])
        return Document.from_pages(did, ref.text.split("\f"), None, "text")
    raise ValueError("DocumentRef needs a path or text")


# --------------------------------------------------------------------------- tables
@dataclass
class Table:
    doc_id: str
    rows: list[dict[str, str]]
    path: Optional[str] = None

    def cite_row(self, i: int, fields: Iterable[str] | None = None) -> Citation:
        row = self.rows[i]
        keys = list(fields) if fields else list(row.keys())
        quote = ", ".join(f"{k}={row.get(k, '')}" for k in keys)
        # +2: header is line 1, first data row is line 2
        return Citation(doc_id=self.doc_id, quote=quote, line_start=i + 2, line_end=i + 2,
                        locator=f"row {i + 2}", verified=True)


def load_table(ref: DocumentRef | str | Path, doc_id: str | None = None) -> Table:
    if isinstance(ref, (str, Path)):
        p = Path(ref)
        if p.exists():
            ref = DocumentRef(path=str(p), doc_id=doc_id)
        else:
            ref = DocumentRef(text=str(ref), doc_id=doc_id)
    if ref.path:
        text = Path(ref.path).read_text(encoding="utf-8")
        did = ref.doc_id or doc_id or Path(ref.path).name
    else:
        text = ref.text or ""
        did = ref.doc_id or doc_id or ("inline-" + hashlib.sha1(text.encode()).hexdigest()[:8])
    reader = csv.DictReader(io.StringIO(text))
    rows = [{(k or "").strip(): (v or "").strip() for k, v in r.items()} for r in reader]
    return Table(doc_id=did, rows=rows, path=ref.path)
