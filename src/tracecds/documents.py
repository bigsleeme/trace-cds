"""User document upload: extract an uploaded file into page-tagged passages.

The plan (Phase 6) wants uploaded PDFs/DOCX chunked into a per-session store and
asked alongside tiered sources. Two adaptations to our reality:

- **No Qdrant** (owner decision Q2): chunks go into a per-session BM25 retriever,
  the same engine the rest of the app uses.
- **A user's own document is NOT an authoritative source.** Its passages are tagged
  tier 5 / trust "unverified" with publisher "your uploaded document (p.N)", so the
  answer is clearly flagged as quoted-from-your-file, not clinically verified. The
  pipeline still checks every statement is actually present in the document (its
  usual grounding guarantee), it just makes no authority claim about it.

Extractors are pure-Python (pypdf for PDF, python-docx for DOCX, stdlib for text).
OCR for scanned PDFs/images (Tesseract) is deferred -- it needs a system binary.
"""

from __future__ import annotations

import io
import re
from datetime import date

from .schema import Passage

# Upload limits (enforced by the caller too, but re-checked here).
MAX_BYTES = 10 * 1024 * 1024        # 10 MB
MAX_CHARS_PER_PAGE = 20_000         # guard against pathological pages
MAX_PASSAGES = 400                  # cap chunks per document
ALLOWED_EXTS = {".pdf", ".docx", ".txt", ".md", ".text"}

DOC_TIER = 5                        # not an authoritative source
DOC_TRUST = "unverified"
DOC_PUBLISHER = "your uploaded document"


class DocumentError(ValueError):
    """Raised for an unsupported, empty, oversized, or unreadable upload."""


def _ext(filename: str) -> str:
    m = re.search(r"(\.[A-Za-z0-9]+)$", filename or "")
    return m.group(1).lower() if m else ""


def _clean(text: str) -> str:
    # collapse runs of blank lines / trailing spaces; keep paragraph breaks
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _chunk(text: str, target: int = 1100, overlap: int = 120) -> list[str]:
    """Split a long block into overlapping word-ish chunks for retrieval."""
    text = text.strip()
    if len(text) <= target:
        return [text] if text else []
    chunks, start = [], 0
    while start < len(text):
        end = min(start + target, len(text))
        # try to break on a sentence/paragraph boundary near the end
        window = text[start:end]
        cut = max(window.rfind(". "), window.rfind("\n"))
        if end < len(text) and cut > target * 0.5:
            end = start + cut + 1
        chunks.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return [c for c in chunks if c]


def _passage(doc_id: str, idx: int, text: str, filename: str, page_label: str,
             page_no: str) -> Passage:
    return Passage(
        passage_id=f"{doc_id}:{idx}",
        text=text,
        drug="",
        section=page_label,
        source_title=filename,
        source_url="",                 # local upload: no public link
        effective_date="",
        is_table=False,
        trust=DOC_TRUST,
        tier=DOC_TIER,
        publisher=(f"{DOC_PUBLISHER} ({page_label})"
                   if page_label and page_label != "document" else DOC_PUBLISHER),
        retrieved_date=date.today().isoformat(),
        page=page_no,
    )


# --------------------------------------------------------------- extractors

def _pages_from_pdf(data: bytes) -> list[tuple[str, str]]:
    from pypdf import PdfReader  # lazy
    try:
        reader = PdfReader(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001
        raise DocumentError("Could not read the PDF (is it a valid, unencrypted file?).") from exc
    if reader.is_encrypted:
        try:
            reader.decrypt("")  # try empty password
        except Exception:  # noqa: BLE001
            raise DocumentError("The PDF is password-protected; remove the password and re-upload.")
    out = []
    for i, page in enumerate(reader.pages, 1):
        try:
            txt = page.extract_text() or ""
        except Exception:  # noqa: BLE001 -- one bad page shouldn't sink the whole doc
            txt = ""
        out.append((str(i), _clean(txt)[:MAX_CHARS_PER_PAGE]))
    return out


def _pages_from_docx(data: bytes) -> list[tuple[str, str]]:
    from docx import Document  # lazy
    try:
        doc = Document(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001
        raise DocumentError("Could not read the Word document.") from exc
    parts = [p.text for p in doc.paragraphs if p.text and p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text and c.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    # DOCX has no fixed pages; treat the whole document as one logical unit
    return [("", _clean("\n".join(parts)))]


def _pages_from_text(data: bytes) -> list[tuple[str, str]]:
    try:
        txt = data.decode("utf-8")
    except UnicodeDecodeError:
        txt = data.decode("latin-1", errors="replace")
    return [("", _clean(txt))]


def extract_passages(filename: str, data: bytes, doc_id: str) -> list[Passage]:
    """Turn an uploaded file into page-tagged, retrievable Passages.

    Raises DocumentError for an unsupported type, an empty/oversized file, or an
    unreadable document.
    """
    if not data:
        raise DocumentError("The uploaded file is empty.")
    if len(data) > MAX_BYTES:
        raise DocumentError(f"File is too large (limit {MAX_BYTES // (1024 * 1024)} MB).")
    ext = _ext(filename)
    if ext not in ALLOWED_EXTS:
        raise DocumentError(f"Unsupported file type '{ext or '?'}'. Allowed: PDF, DOCX, TXT, MD.")

    if ext == ".pdf":
        pages = _pages_from_pdf(data)
    elif ext == ".docx":
        pages = _pages_from_docx(data)
    else:
        pages = _pages_from_text(data)

    passages: list[Passage] = []
    idx = 0
    for page_no, page_text in pages:
        if not page_text:
            continue
        page_label = f"page {page_no}" if page_no else "document"
        for chunk in _chunk(page_text):
            passages.append(_passage(doc_id, idx, chunk, filename, page_label, page_no))
            idx += 1
            if len(passages) >= MAX_PASSAGES:
                break
        if len(passages) >= MAX_PASSAGES:
            break

    if not passages:
        raise DocumentError("No readable text was found (a scanned PDF needs OCR, which isn't supported yet).")
    return passages
