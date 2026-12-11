from tracecds.pipeline import TraceCDS
from tracecds.schema import Passage
from tracecds.verdict import build_verdict


def _p(pid, tier):
    return Passage(passage_id=pid, text=f"text {pid}", drug="exampledrug",
                   section="S", source_title="T", source_url=f"https://x/{pid}", tier=tier)


def test_tier1_only_is_high_confidence_and_supported():
    sources = {1: _p("P1", 1), 2: _p("P2", 1)}
    v = build_verdict([("Contraindicated in severe renal impairment [S1][S2].", [1, 2])], sources)
    assert v.claims and not v.unverified_claims
    assert v.claims[0].status == "supported"
    assert v.claims[0].tier == 1
    assert v.confidence == "high"
    assert v.confidence_score >= 80
    assert v.summary.startswith("Contraindicated")


def test_tier5_claim_is_unverified_and_low():
    sources = {1: _p("P1", 5)}
    v = build_verdict([("Some forum claim [S1].", [1])], sources)
    assert not v.claims
    assert v.unverified_claims and v.unverified_claims[0].status == "unverified"
    assert v.confidence == "low"
    # summary still falls back to the (only) claim rather than being empty
    assert v.summary.startswith("Some forum")


def test_best_tier_dominates_but_weakest_pulls_down():
    # one strong (tier 1) + one weak (tier 4) supporting source on one claim
    sources = {1: _p("P1", 1), 2: _p("P2", 4)}
    v = build_verdict([("Mixed support [S1][S2].", [1, 2])], sources)
    assert v.claims[0].tier == 1  # best tier wins the claim status
    assert v.claims[0].status == "supported"
    # score is below a pure tier-1 answer because the weakest source is tier 4
    pure = build_verdict([("A [S1]", [1])], {1: _p("P1", 1)})
    assert v.confidence_score < pure.confidence_score


def test_empty_when_no_statements():
    v = build_verdict([], {})
    assert v.summary == ""
    assert v.confidence == "low"
    assert v.confidence_score == 0


def test_score_is_deterministic():
    sources = {1: _p("P1", 2), 2: _p("P2", 2), 3: _p("P3", 2)}
    pair = [("A [S1][S2].", [1, 2]), ("B [S3].", [3])]
    a = build_verdict(pair, sources)
    b = build_verdict(pair, sources)
    assert a.to_dict() == b.to_dict()
    # three distinct corroborating sources -> corroboration bonus is reflected
    assert "corroborating" in a.basis


def test_pipeline_attaches_verdict(passages):
    ans = TraceCDS(passages).ask("What are the contraindications for exampledrug?")
    assert ans.status == "answered"
    assert ans.verdict is not None
    assert ans.verdict.summary
    # FDA-label answer -> tier 1 -> supported, high confidence
    assert ans.verdict.confidence == "high"
    assert all(c.status == "supported" for c in ans.verdict.claims)
    # round-trips through to_dict for the API
    d = ans.to_dict()
    assert d["verdict"]["confidence"] == "high"
    assert d["verdict"]["claims"]
