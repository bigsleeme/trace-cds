"""Verdict + confidence layer (single-model, code-computed).

Owner decision Q1 (docs/DECISIONS.md): keep the single generator model and build
the verdict / confidence / claim breakdown around it *in code* -- no multi-model
ensemble, no extra LLM call. The verdict is assembled only from statements that
already passed the pipeline's entailment and citation checks, so it introduces
**no new claim**: every line here is one the pipeline already grounded and
verified against a cited source. The confidence score is deterministic and
derived from source tier + corroboration, so the same answer always scores the
same (defensible and reproducible, which is the point of TraceCDS).

The plan's Phase-3 "N of 3 models agree" field does not apply in the single-model
configuration and is omitted; a `models_agreeing` hook can be added when the
ensemble (D3, behind TRACECDS_ENSEMBLE) is built.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

# A claim is "supported" when its best (lowest-numbered) cited source is tier 1-3
# (regulatory / peer-reviewed-or-trial / recognized reference). A claim whose only
# support is tier 4-5 (professional media / unverified) is surfaced separately.
SUPPORTED_MAX_TIER = 3

# 1 best .. 5 worst -> a 0-100 trust weight used for the confidence score.
_TIER_WEIGHT = {1: 100, 2: 86, 3: 70, 4: 48, 5: 25}

# Confidence bands on the 0-100 score.
_HIGH = 80
_MODERATE = 55


def _weight(tier: int) -> int:
    return _TIER_WEIGHT.get(int(tier), 25)


@dataclass
class ClaimVerdict:
    """One verified statement, with the sources that support it and its status."""

    text: str
    sources: list[str] = field(default_factory=list)  # citation labels, e.g. ["S1", "S3"]
    tier: int = 5          # best (lowest-numbered) supporting tier
    tier_label: str = ""
    status: str = "supported"  # "supported" | "unverified"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Verdict:
    """Plain-language verdict with a deterministic confidence score and the
    claim-by-claim breakdown the UI renders."""

    summary: str = ""
    confidence: str = "low"     # "high" | "moderate" | "low"
    confidence_score: int = 0   # 0-100
    basis: str = ""             # plain-language reason for the score
    claims: list[ClaimVerdict] = field(default_factory=list)
    unverified_claims: list[ClaimVerdict] = field(default_factory=list)
    conflicts: list[dict] = field(default_factory=list)
    diagram: str = ""  # Mermaid provenance flowchart (built from supported claims)

    def to_dict(self) -> dict[str, Any]:
        return {
            "summary": self.summary,
            "confidence": self.confidence,
            "confidence_score": self.confidence_score,
            "basis": self.basis,
            "claims": [c.to_dict() for c in self.claims],
            "unverified_claims": [c.to_dict() for c in self.unverified_claims],
            "conflicts": self.conflicts,
            "diagram_mermaid": self.diagram,
        }


def _tier_label(tier: int) -> str:
    # local import: trust has no schema/verdict dependency, avoids import-order surprises
    from .trust import tier_meta
    return tier_meta(tier)["label"]


def _band(score: int) -> str:
    if score >= _HIGH:
        return "high"
    if score >= _MODERATE:
        return "moderate"
    return "low"


def build_verdict(stmt_cites: list[tuple[str, list[int]]], sources: dict[int, Any]) -> Verdict:
    """Assemble a Verdict from verified statements and their cited source numbers.

    stmt_cites : [(statement_text, [source_number, ...]), ...] in answer order.
                 Source numbers index into `sources` (the same numbering the [S#]
                 citation labels use).
    sources    : {source_number: Passage}. Each Passage carries an integer `tier`.

    Pure and deterministic: no I/O, no model call.
    """
    claims: list[ClaimVerdict] = []
    unverified: list[ClaimVerdict] = []
    all_tiers: list[int] = []

    for text, cited in stmt_cites:
        tiers = [int(sources[n].tier) for n in cited if n in sources]
        if not tiers:
            # A kept statement with no resolvable citation is an edge case; treat it
            # as unverified rather than dropping it silently.
            cv = ClaimVerdict(text=text, sources=[f"S{n}" for n in cited],
                              tier=5, tier_label=_tier_label(5), status="unverified")
            unverified.append(cv)
            continue
        best = min(tiers)
        all_tiers.extend(tiers)
        cv = ClaimVerdict(
            text=text,
            sources=[f"S{n}" for n in cited],
            tier=best,
            tier_label=_tier_label(best),
            status="supported" if best <= SUPPORTED_MAX_TIER else "unverified",
        )
        (claims if cv.status == "supported" else unverified).append(cv)

    verdict = Verdict(claims=claims, unverified_claims=unverified)

    # Summary: the first supported claim (already grounded + verified), else the
    # first unverified claim, else empty. Never a newly written sentence.
    if claims:
        verdict.summary = claims[0].text
    elif unverified:
        verdict.summary = unverified[0].text

    verdict.confidence_score, verdict.basis = _score(claims, unverified, all_tiers, sources)
    verdict.confidence = _band(verdict.confidence_score)
    return verdict


def _score(claims, unverified, all_tiers, sources) -> tuple[int, str]:
    """Deterministic 0-100 confidence from source tier + corroboration.

    Dominated by the best source present, pulled toward the weakest, bumped a
    little for multiple distinct corroborating sources, and docked when some
    claims rest only on tier 4-5 sources.
    """
    if not all_tiers:
        return 0, "No tier 1-3 source supports any claim."

    best, worst = min(all_tiers), max(all_tiers)
    base = 0.6 * _weight(best) + 0.4 * _weight(worst)

    # distinct supporting sources across supported claims
    distinct = len({s for c in claims for s in c.sources})
    corroboration = 8 if distinct >= 3 else 4 if distinct == 2 else 0

    penalty = 8 if unverified else 0

    score = int(round(base + corroboration - penalty))
    score = max(0, min(100, score))

    bits = []
    n_sup = len(claims)
    if n_sup:
        if best == worst:
            bits.append(f"{n_sup} supported claim(s) from tier-{best} ({_tier_label(best)}) sources")
        else:
            bits.append(f"{n_sup} supported claim(s) from tier-{best} ({_tier_label(best)}) "
                        f"to tier-{worst} ({_tier_label(worst)}) sources")
    if distinct >= 2:
        bits.append(f"{distinct} corroborating sources")
    if unverified:
        bits.append(f"{len(unverified)} claim(s) rest only on tier 4-5 sources")
    basis = "; ".join(bits) + "." if bits else "Confidence from source tier."
    return score, basis
