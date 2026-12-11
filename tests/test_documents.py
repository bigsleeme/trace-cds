import io

import pytest

from tracecds.documents import DocumentError, extract_passages
from tracecds.pipeline import TraceCDS
from tracecds.retrieval import BM25Retriever

TXT = (b"Contraindications\n\nExampledrug is contraindicated in patients with severe renal "
       b"impairment. The recommended starting dose is 500 mg twice daily with meals.\n")


def test_extract_txt_tags_as_non_authoritative():
    ps = extract_passages("notes.txt", TXT, "doc_1")
    assert ps
    p = ps[0]
    assert p.tier == 5 and p.trust == "unverified"
    assert "uploaded document" in p.publisher
    assert p.source_url == ""              # local upload -> no public link
    assert p.passage_id.startswith("doc_1:")


def test_extract_docx():
    docx = pytest.importorskip("docx")
    d = docx.Document()
    d.add_paragraph("Exampledrug is contraindicated in severe renal impairment.")
    d.add_paragraph("The starting dose is 500 mg twice daily.")
    buf = io.BytesIO()
    d.save(buf)
    ps = extract_passages("label.docx", buf.getvalue(), "doc_2")
    assert ps and "contraindicated" in ps[0].text.lower()
    assert ps[0].tier == 5


def test_unsupported_type_rejected():
    with pytest.raises(DocumentError):
        extract_passages("malware.exe", b"MZ...", "doc_3")


def test_empty_file_rejected():
    with pytest.raises(DocumentError):
        extract_passages("empty.txt", b"", "doc_4")


def test_no_text_rejected():
    with pytest.raises(DocumentError):
        extract_passages("blank.txt", b"   \n  \n", "doc_5")


def test_pipeline_document_mode_answers_and_flags():
    ps = extract_passages("notes.txt", TXT, "doc_6")
    system = TraceCDS(ps, retriever=BM25Retriever(ps), web=None, clinical=None)
    ans = system.ask("What are the contraindications for exampledrug?", mode="document")
    assert ans.status == "answered"
    assert ans.citations and all(c.passage.tier == 5 for c in ans.citations)
    # flagged as beyond-authoritative somewhere in limitations
    assert any("not an authoritative source" in n for n in ans.limitations)
    # verdict surfaces these as unverified (tier 5), not supported
    assert ans.verdict is not None
    assert not ans.verdict.claims and ans.verdict.unverified_claims


def test_pipeline_document_mode_abstains_off_topic():
    ps = extract_passages("notes.txt", TXT, "doc_7")
    system = TraceCDS(ps, retriever=BM25Retriever(ps), web=None, clinical=None)
    ans = system.ask("What is the capital of France?", mode="document")
    assert ans.status == "abstained"
