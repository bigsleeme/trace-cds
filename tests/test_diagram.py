from tracecds.diagram import claims_mermaid
from tracecds.pipeline import TraceCDS

VERDICT = {
    "confidence": "high", "confidence_score": 100,
    "claims": [
        {"text": "Contraindicated in severe renal impairment [S1].",
         "sources": ["S1", "S2"], "tier": 1, "tier_label": "Regulatory", "status": "supported"},
    ],
    "unverified_claims": [
        {"text": "A forum said something [S3].", "sources": ["S3"], "tier": 5,
         "tier_label": "Unverified", "status": "unverified"},
    ],
}
CITES = [
    {"label": "S1", "tier": 1, "tier_label": "Regulatory", "source_url": "https://fda.gov/x"},
    {"label": "S2", "tier": 1, "tier_label": "Regulatory", "source_url": "https://dailymed.nlm.nih.gov/y"},
    {"label": "S3", "tier": 5, "tier_label": "Unverified", "source_url": "https://reddit.com/z"},
]


def test_builds_flowchart_from_supported_claims_only():
    m = claims_mermaid(VERDICT, CITES)
    assert m.startswith("flowchart TD")
    assert "V --> C0" in m
    assert "C0 --> S_S1" in m and "C0 --> S_S2" in m
    # unverified claim's source (S3) must NOT appear -- diagram is supported-only
    assert "S_S3" not in m and "reddit" not in m


def test_source_nodes_link_to_validated_urls():
    m = claims_mermaid(VERDICT, CITES)
    assert 'click S_S1 "https://fda.gov/x" _blank' in m
    assert 'click S_S2 "https://dailymed.nlm.nih.gov/y" _blank' in m


def test_rejects_non_http_urls():
    bad = [{"label": "S1", "tier": 1, "tier_label": "Regulatory", "source_url": "javascript:alert(1)"}]
    v = {"confidence": "low", "confidence_score": 10,
         "claims": [{"text": "x", "sources": ["S1"], "tier": 1, "tier_label": "Regulatory"}]}
    m = claims_mermaid(v, bad)
    assert "javascript:" not in m
    assert "click" not in m  # no valid URL -> no click directive, but node still drawn
    assert "S_S1" in m


def test_empty_without_verdict_or_claims():
    assert claims_mermaid(None, CITES) == ""
    assert claims_mermaid({"claims": []}, CITES) == ""
    # supported claim whose sources resolve to nothing -> nothing to draw
    assert claims_mermaid({"claims": [{"text": "x", "sources": ["S9"]}]}, CITES) == ""


def test_labels_are_sanitized():
    v = {"confidence": "high", "confidence_score": 100,
         "claims": [{"text": 'He said "quote" [S1] <b>x</b>', "sources": ["S1"],
                     "tier": 1, "tier_label": "Regulatory"}]}
    m = claims_mermaid(v, CITES)
    assert '"quote"' not in m  # double quotes replaced
    assert "<b>" not in m and "[S1]" not in m  # tags + citation markers stripped


def test_pipeline_populates_diagram(passages):
    ans = TraceCDS(passages).ask("What are the contraindications for exampledrug?")
    assert ans.verdict is not None
    assert ans.verdict.diagram.startswith("flowchart TD")
    assert ans.to_dict()["verdict"]["diagram_mermaid"].startswith("flowchart TD")
