import csv
import io
import json

import pytest

from tracecds.export import (FORMATS, export_filename, render_export, to_bibtex,
                             to_csv, to_json, to_markdown, to_ris)

ANS = {
    "question": "What are the contraindications for exampledrug?",
    "status": "answered",
    "statements": ["Exampledrug is contraindicated in severe renal impairment [S1]."],
    "verdict": {
        "summary": "Exampledrug is contraindicated in severe renal impairment [S1].",
        "confidence": "high", "confidence_score": 100,
        "basis": "1 supported claim(s) from tier-1 (Regulatory) sources.",
        "claims": [{"text": "Contraindicated in severe renal impairment [S1].",
                    "sources": ["S1"], "tier": 1, "tier_label": "Regulatory", "status": "supported"}],
        "unverified_claims": [], "conflicts": [],
    },
    "citations": [{
        "label": "S1", "tier": 1, "tier_label": "Regulatory",
        "source_title": "FDA label: exampledrug", "section": "Contraindications",
        "effective_date": "2026-09-09", "publisher": "fda.gov",
        "source_url": "https://dailymed.nlm.nih.gov/x", "passage_id": "p1",
        "text": "...", "drug": "exampledrug", "is_table": False, "trust": "approved",
    }],
    "warnings": [], "limitations": [], "criteria": [], "removed_statements": [],
}


def test_markdown_has_verdict_sources_and_footer():
    md = to_markdown(ANS)
    assert "## Verdict (high confidence · 100/100)" in md
    assert "## Sources" in md
    assert "https://dailymed.nlm.nih.gov/x" in md
    assert "Generated" in md and "Research use only" in md
    verdict_block = md.split("## Verdict")[1].split("## Answer")[0]  # just the verdict section
    assert "[S1]" not in verdict_block  # citation markers stripped in the verdict summary


def test_json_roundtrips_and_adds_meta():
    d = json.loads(to_json(ANS))
    assert d["question"] == ANS["question"]
    assert d["generated_on"] and d["disclaimer"]


def test_csv_lists_sources_with_tier():
    rows = list(csv.reader(io.StringIO(to_csv(ANS))))
    assert rows[0][:3] == ["label", "tier", "tier_label"]
    assert rows[1][0] == "S1" and rows[1][1] == "1"
    assert "dailymed" in rows[1][-1]


def test_bibtex_entry_well_formed():
    bib = to_bibtex(ANS)
    assert bib.startswith("@misc{tracecds_S1")
    assert "url = {https://dailymed.nlm.nih.gov/x}" in bib
    assert "year = {2026}" in bib
    assert "Tier 1 Regulatory" in bib


def test_ris_entry_well_formed():
    ris = to_ris(ANS)
    assert "TY  - ELEC" in ris and "ER  - " in ris
    assert "UR  - https://dailymed.nlm.nih.gov/x" in ris
    assert "PY  - 2026" in ris


def test_render_export_text_and_filename():
    body, mime, ext = render_export(ANS, "markdown")
    assert isinstance(body, bytes) and b"Verdict" in body
    assert "markdown" in mime and ext == "md"
    name = export_filename(ANS, "csv")
    assert name.startswith("tracecds-") and name.endswith(".csv")


def test_unknown_format_raises():
    with pytest.raises(KeyError):
        render_export(ANS, "pdf")


def test_docx_and_xlsx_are_bytes():
    # python-docx and openpyxl are installed in the dev/prod venv
    docx = pytest.importorskip("docx")  # noqa: F841
    openpyxl = pytest.importorskip("openpyxl")  # noqa: F841
    dbody, dmime, dext = render_export(ANS, "docx")
    xbody, xmime, xext = render_export(ANS, "xlsx")
    # Office Open XML files are zip archives -> start with PK
    assert dbody[:2] == b"PK" and dext == "docx"
    assert xbody[:2] == b"PK" and xext == "xlsx"


def test_all_formats_declared():
    assert set(FORMATS) == {"markdown", "json", "csv", "bibtex", "ris", "docx", "xlsx"}
