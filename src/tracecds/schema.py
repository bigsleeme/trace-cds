"""Core data structures shared across the pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any


def _tier_label(tier: int) -> str:
    # local import to avoid any import-order surprises; trust has no schema dep
    from .trust import tier_meta
    return tier_meta(tier)["label"]


@dataclass
class Passage:
    """A retrievable unit of source text with full provenance."""

    passage_id: str
    text: str
    drug: str
    section: str
    source_title: str
    source_url: str
    effective_date: str = ""
    is_table: bool = False
    trust: str = "approved"  # legacy: "approved" | "reputable" | "unverified" (see trust.py)
    tier: int = 1            # 1 Regulatory .. 5 Unverified (see trust.py); labels are tier 1
    publisher: str = ""      # e.g. "fda.gov", or "FDA label" for label passages
    retrieved_date: str = "" # ISO date the passage was fetched (provenance)
    page: str = ""           # page/section locator within the source, if any

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Passage":
        return cls(**d)


@dataclass
class Citation:
    """A source shown to the user, numbered as it appears in the answer."""

    label: str  # e.g. "S1"
    passage: Passage
    score: float = 0.0


@dataclass
class CriterionCheck:
    """Result of checking one FDA non-device CDS criterion."""

    criterion: int
    name: str
    passed: bool
    detail: str


@dataclass
class Answer:
    """Final response: grounded statements, their sources, and the audit trail."""

    question: str
    status: str  # "answered" | "abstained" | "blocked"
    statements: list[str] = field(default_factory=list)
    citations: list[Citation] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    criteria: list[CriterionCheck] = field(default_factory=list)
    removed_statements: list[dict[str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    message: str = ""
    verdict: Any = None  # verdict.Verdict | None -- plain-language verdict + confidence

    def to_dict(self) -> dict[str, Any]:
        return {
            "question": self.question,
            "status": self.status,
            "message": self.message,
            "statements": self.statements,
            "citations": [
                {"label": c.label, "score": round(c.score, 4),
                 "tier_label": _tier_label(c.passage.tier), **c.passage.to_dict()}
                for c in self.citations
            ],
            "limitations": self.limitations,
            "warnings": self.warnings,
            "criteria": [asdict(c) for c in self.criteria],
            "removed_statements": self.removed_statements,
            "verdict": self.verdict.to_dict() if self.verdict is not None else None,
        }
