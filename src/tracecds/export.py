"""Answer exports: turn an Answer.to_dict() into shareable / citable files.

Every export carries the same spine the plan asks for: the verdict + confidence,
the claims, the full source list with tier and link, a generated-on date, and the
research-use disclaimer. Text formats (Markdown, JSON, CSV, BibTeX, RIS) use only
the standard library. DOCX and XLSX use pure-Python python-docx / openpyxl and are
optional: if the library is missing, `render_export` raises ExportUnavailable and
the caller returns a clean 501 rather than crashing the service.

PDF is intentionally not server-rendered here: WeasyPrint needs system libraries
(cairo/pango) we don't want to add to the live Mac service. The chat offers
"Print / Save as PDF" client-side instead (browser print of the answer)."""

from __future__ import annotations

import csv
import io
import json
import re
from datetime import date
from typing import Any

DISCLAIMER = ("Research use only. Not medical advice and not a medical device. "
              "Every statement is checked against its cited source; verify against "
              "the primary source before relying on it.")

# format -> (mime type, file extension)
FORMATS: dict[str, tuple[str, str]] = {
    "markdown": ("text/markdown; charset=utf-8", "md"),
    "json": ("application/json; charset=utf-8", "json"),
    "csv": ("text/csv; charset=utf-8", "csv"),
    "bibtex": ("application/x-bibtex; charset=utf-8", "bib"),
    "ris": ("application/x-research-info-systems; charset=utf-8", "ris"),
    "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx"),
    "xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"),
}


class ExportUnavailable(RuntimeError):
    """Raised when an export format needs an optional dependency that isn't installed."""


# --------------------------------------------------------------------- helpers

def _generated_on() -> str:
    return date.today().isoformat()


def _year(effective_date: str) -> str:
    """First 4-digit year found in an effective/retrieved date string, else ''."""
    m = re.search(r"\d{4}", effective_date or "")
    return m.group(0) if m else ""


def _citations(ans: dict) -> list[dict]:
    return ans.get("citations") or []


def _verdict(ans: dict) -> dict | None:
    return ans.get("verdict")


def _strip_cites(text: str) -> str:
    """Drop [S#] citation markers for plain-prose exports (sources are listed anyway)."""
    return re.sub(r"\s*\[S\d+\]", "", text or "").strip()


# --------------------------------------------------------------------- markdown

def to_markdown(ans: dict) -> str:
    out: list[str] = []
    q = ans.get("question", "")
    out.append(f"# TraceCDS answer\n")
    if q:
        out.append(f"**Question:** {q}\n")

    v = _verdict(ans)
    if v and v.get("summary"):
        conf = v.get("confidence", "")
        score = v.get("confidence_score", "")
        out.append(f"## Verdict ({conf} confidence · {score}/100)\n")
        out.append(f"{_strip_cites(v['summary'])}\n")
        if v.get("basis"):
            out.append(f"_{v['basis']}_\n")

    stmts = ans.get("statements") or []
    if stmts:
        out.append("## Answer\n")
        for s in stmts:
            out.append(f"- {s}")
        out.append("")

    if v and v.get("unverified_claims"):
        out.append("## Not confirmed by an authoritative source\n")
        for c in v["unverified_claims"]:
            src = ", ".join(c.get("sources", []))
            out.append(f"- {_strip_cites(c.get('text',''))} "
                       f"({src}, tier {c.get('tier')} {c.get('tier_label','')})")
        out.append("")

    if v and v.get("diagram_mermaid"):
        out.append("## Provenance diagram\n")
        out.append("```mermaid")
        out.append(v["diagram_mermaid"])
        out.append("```\n")

    cites = _citations(ans)
    if cites:
        out.append("## Sources\n")
        for c in cites:
            where = c.get("source_title", "")
            if c.get("section") and c["section"] != where:
                where += f" · {c['section']}"
            eff = f" · effective {c['effective_date']}" if c.get("effective_date") else ""
            out.append(f"- **[{c.get('label')}]** (tier {c.get('tier')} {c.get('tier_label','')}) "
                       f"{where}{eff}\n  {c.get('source_url','')}")
        out.append("")

    warns = ans.get("warnings") or []
    for w in warns:
        out.append(f"> ⚠ {w}")
    if warns:
        out.append("")

    out.append(f"---\n_Generated {_generated_on()} by TraceCDS. {DISCLAIMER}_")
    return "\n".join(out)


# --------------------------------------------------------------------- json

def to_json(ans: dict) -> str:
    payload = dict(ans)
    payload["generated_on"] = _generated_on()
    payload["disclaimer"] = DISCLAIMER
    return json.dumps(payload, ensure_ascii=False, indent=2)


# --------------------------------------------------------------------- csv

def to_csv(ans: dict) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["label", "tier", "tier_label", "source_title", "section",
                "effective_date", "publisher", "url"])
    for c in _citations(ans):
        w.writerow([c.get("label", ""), c.get("tier", ""), c.get("tier_label", ""),
                    c.get("source_title", ""), c.get("section", ""),
                    c.get("effective_date", ""), c.get("publisher", ""),
                    c.get("source_url", "")])
    return buf.getvalue()


# --------------------------------------------------------------------- bibtex / ris

def _bib_key(c: dict) -> str:
    base = re.sub(r"[^A-Za-z0-9]", "", (c.get("publisher") or c.get("source_title") or "src"))[:20]
    return f"tracecds_{c.get('label','S')}_{base or 'src'}"


def to_bibtex(ans: dict) -> str:
    entries = []
    for c in _citations(ans):
        fields = [
            f"  title = {{{c.get('source_title','')}}}",
            f"  howpublished = {{\\url{{{c.get('source_url','')}}}}}",
            f"  url = {{{c.get('source_url','')}}}",
        ]
        if c.get("publisher"):
            fields.append(f"  publisher = {{{c['publisher']}}}")
        yr = _year(c.get("effective_date", ""))
        if yr:
            fields.append(f"  year = {{{yr}}}")
        fields.append(f"  note = {{Tier {c.get('tier')} {c.get('tier_label','')}; "
                      f"accessed {_generated_on()}}}")
        entries.append("@misc{" + _bib_key(c) + ",\n" + ",\n".join(fields) + "\n}")
    return "\n\n".join(entries) + ("\n" if entries else "")


def to_ris(ans: dict) -> str:
    out = []
    for c in _citations(ans):
        out.append("TY  - ELEC")
        out.append(f"TI  - {c.get('source_title','')}")
        if c.get("publisher"):
            out.append(f"PB  - {c['publisher']}")
        yr = _year(c.get("effective_date", ""))
        if yr:
            out.append(f"PY  - {yr}")
        out.append(f"UR  - {c.get('source_url','')}")
        out.append(f"N1  - Tier {c.get('tier')} {c.get('tier_label','')}; accessed {_generated_on()}")
        out.append("ER  - ")
        out.append("")
    return "\n".join(out)


# --------------------------------------------------------------------- docx

def to_docx(ans: dict) -> bytes:
    try:
        from docx import Document  # type: ignore
    except ImportError as exc:  # noqa: BLE001
        raise ExportUnavailable("DOCX export requires python-docx") from exc

    doc = Document()
    doc.add_heading("TraceCDS answer", level=0)
    if ans.get("question"):
        p = doc.add_paragraph()
        p.add_run("Question: ").bold = True
        p.add_run(ans["question"])

    v = _verdict(ans)
    if v and v.get("summary"):
        doc.add_heading(f"Verdict ({v.get('confidence','')} confidence · "
                        f"{v.get('confidence_score','')}/100)", level=1)
        doc.add_paragraph(_strip_cites(v["summary"]))
        if v.get("basis"):
            doc.add_paragraph(v["basis"]).italic = True

    if ans.get("statements"):
        doc.add_heading("Answer", level=1)
        for s in ans["statements"]:
            doc.add_paragraph(s, style="List Bullet")

    if v and v.get("unverified_claims"):
        doc.add_heading("Not confirmed by an authoritative source", level=1)
        for c in v["unverified_claims"]:
            doc.add_paragraph(
                f"{_strip_cites(c.get('text',''))} "
                f"({', '.join(c.get('sources', []))}, tier {c.get('tier')} {c.get('tier_label','')})",
                style="List Bullet")

    cites = _citations(ans)
    if cites:
        doc.add_heading("Sources", level=1)
        for c in cites:
            p = doc.add_paragraph(style="List Bullet")
            p.add_run(f"[{c.get('label')}] ").bold = True
            where = c.get("source_title", "")
            if c.get("section") and c["section"] != where:
                where += f" · {c['section']}"
            eff = f" · effective {c['effective_date']}" if c.get("effective_date") else ""
            p.add_run(f"(tier {c.get('tier')} {c.get('tier_label','')}) {where}{eff}\n")
            p.add_run(c.get("source_url", "")).italic = True

    for w in ans.get("warnings") or []:
        doc.add_paragraph(f"⚠ {w}")

    doc.add_paragraph()
    foot = doc.add_paragraph(f"Generated {_generated_on()} by TraceCDS. {DISCLAIMER}")
    foot.italic = True

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# --------------------------------------------------------------------- xlsx

def to_xlsx(ans: dict) -> bytes:
    try:
        from openpyxl import Workbook  # type: ignore
    except ImportError as exc:  # noqa: BLE001
        raise ExportUnavailable("XLSX export requires openpyxl") from exc

    wb = Workbook()

    # Sheet 1: Verdict + claims
    ws = wb.active
    ws.title = "Claims"
    ws.append(["Question", ans.get("question", "")])
    v = _verdict(ans)
    if v:
        ws.append(["Verdict", _strip_cites(v.get("summary", ""))])
        ws.append(["Confidence", f"{v.get('confidence','')} ({v.get('confidence_score','')}/100)"])
        ws.append(["Basis", v.get("basis", "")])
    ws.append([])
    ws.append(["Claim", "Status", "Sources", "Best tier", "Tier label"])
    for c in (v.get("claims", []) + v.get("unverified_claims", [])) if v else []:
        ws.append([_strip_cites(c.get("text", "")), c.get("status", ""),
                   ", ".join(c.get("sources", [])), c.get("tier", ""), c.get("tier_label", "")])

    # Sheet 2: Sources
    ws2 = wb.create_sheet("Sources")
    ws2.append(["Label", "Tier", "Tier label", "Source title", "Section",
                "Effective date", "Publisher", "URL"])
    for c in _citations(ans):
        ws2.append([c.get("label", ""), c.get("tier", ""), c.get("tier_label", ""),
                    c.get("source_title", ""), c.get("section", ""),
                    c.get("effective_date", ""), c.get("publisher", ""), c.get("source_url", "")])

    # Sheet 3: Meta
    ws3 = wb.create_sheet("Meta")
    ws3.append(["Generated", _generated_on()])
    ws3.append(["Disclaimer", DISCLAIMER])
    for w in ans.get("warnings") or []:
        ws3.append(["Warning", w])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# --------------------------------------------------------------------- dispatch

_TEXT_RENDERERS = {
    "markdown": to_markdown,
    "json": to_json,
    "csv": to_csv,
    "bibtex": to_bibtex,
    "ris": to_ris,
}
_BINARY_RENDERERS = {
    "docx": to_docx,
    "xlsx": to_xlsx,
}


def render_export(ans: dict, fmt: str) -> tuple[bytes, str, str]:
    """Render `ans` (an Answer.to_dict()) to `fmt`.

    Returns (data_bytes, mime_type, file_extension). Raises KeyError for an unknown
    format and ExportUnavailable when an optional dependency is missing.
    """
    if fmt not in FORMATS:
        raise KeyError(fmt)
    mime, ext = FORMATS[fmt]
    if fmt in _TEXT_RENDERERS:
        return _TEXT_RENDERERS[fmt](ans).encode("utf-8"), mime, ext
    return _BINARY_RENDERERS[fmt](ans), mime, ext


def export_filename(ans: dict, fmt: str) -> str:
    """A tidy download filename: tracecds-<slug>-<date>.<ext>."""
    ext = FORMATS.get(fmt, ("", "dat"))[1]
    q = ans.get("question", "answer")
    slug = re.sub(r"[^a-z0-9]+", "-", q.lower()).strip("-")[:40] or "answer"
    return f"tracecds-{slug}-{_generated_on()}.{ext}"
