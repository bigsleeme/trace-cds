"""Provenance diagrams (Mermaid), built ONLY from supported claims.

The plan (Phase 4) asks for diagrams "built only from supported claims, each node
links to its source." The honest, deterministic version of that -- no LLM, no
fabrication, every node traceable -- is a **provenance flowchart**: the verdict at
the top, each supported claim beneath it, and under each claim the sources that
support it, tier-coloured and linking out to the source URL.

This is exactly TraceCDS's differentiator made visual: you can *see* that every
claim traces to a regulatory/peer-reviewed source. Mechanism-of-action and
drug-structure diagrams (Cytoscape/RDKit/3Dmol/Mol*) are deferred -- they need
chemical-data connectors (PubChem/PDB) and, for free-text mechanism graphs, a
generation step we can't yet verify claim-by-claim (see DECISIONS.md).

Output is a Mermaid source string; the client renders it. URLs are validated here
(http/https only) so the rendered `click` directives can't carry a javascript: URL.
"""

from __future__ import annotations

import re
from typing import Any

_MAX_LABEL = 72  # keep node labels readable

# Mermaid node styles per source tier (fill + stroke), matching the UI tier ramp.
_TIER_STYLE = {
    1: "fill:#163a28,stroke:#6cc98f,color:#e8f5ee",
    2: "fill:#143530,stroke:#5bbfa6,color:#e6f4ef",
    3: "fill:#3a3113,stroke:#e0ad4c,color:#f5eede",
    4: "fill:#3a2113,stroke:#e4703f,color:#f5e4dc",
    5: "fill:#3a1614,stroke:#ef6e5a,color:#f5dedb",
}


def _safe_label(text: str) -> str:
    """Make text safe for a quoted Mermaid node label: strip [S#] markers, collapse
    whitespace, drop quotes/brackets Mermaid would choke on, and truncate."""
    t = re.sub(r"\s*\[S\d+\]", "", text or "")
    t = " ".join(t.split())
    t = t.replace('"', "'").replace("[", "(").replace("]", ")")
    for ch in "<>{}|":
        t = t.replace(ch, "")
    if len(t) > _MAX_LABEL:
        t = t[: _MAX_LABEL - 1].rstrip() + "…"
    return t


def _safe_url(url: str) -> str:
    """Only allow http/https URLs through to a Mermaid click directive."""
    u = (url or "").strip()
    if u.lower().startswith(("http://", "https://")) and '"' not in u:
        return u
    return ""


def claims_mermaid(verdict: dict[str, Any] | None, citations: list[dict] | None) -> str:
    """Build a Mermaid flowchart from a verdict dict + citation dicts.

    Nodes: verdict -> each supported claim -> each supporting source. Source nodes
    are tier-coloured and link to their URL. Returns "" when there is nothing to
    draw (no verdict, or no supported claims with resolvable sources).
    """
    if not verdict:
        return ""
    claims = verdict.get("claims") or []  # supported claims only
    if not claims:
        return ""

    by_label = {c.get("label"): c for c in (citations or [])}

    lines = ["flowchart TD"]
    conf = verdict.get("confidence", "")
    score = verdict.get("confidence_score", "")
    vlabel = _safe_label(f"Verdict — {conf} confidence · {score}/100")
    lines.append(f'  V["{vlabel}"]')

    used_sources: dict[str, dict] = {}
    edges: list[str] = []
    clicks: list[str] = []

    drew_claim = False
    for i, claim in enumerate(claims):
        srcs = [s for s in (claim.get("sources") or []) if s in by_label]
        if not srcs:
            continue  # a supported claim must trace to a real source to appear
        drew_claim = True
        cid = f"C{i}"
        lines.append(f'  {cid}["{_safe_label(claim.get("text", ""))}"]')
        edges.append(f"  V --> {cid}")
        for label in srcs:
            cit = by_label[label]
            sid = f"S_{re.sub(r'[^A-Za-z0-9]', '_', str(label))}"
            if sid not in used_sources:
                used_sources[sid] = cit
                tier = int(cit.get("tier", 5) or 5)
                tlabel = cit.get("tier_label", "")
                lines.append(f'  {sid}["{_safe_label(f"{label} · tier {tier} {tlabel}")}"]')
                url = _safe_url(cit.get("source_url", ""))
                if url:
                    clicks.append(f'  click {sid} "{url}" _blank')
            edges.append(f"  {cid} --> {sid}")

    if not drew_claim:
        return ""

    lines += edges + clicks

    # tier styling
    for sid, cit in used_sources.items():
        tier = int(cit.get("tier", 5) or 5)
        style = _TIER_STYLE.get(tier, _TIER_STYLE[5])
        lines.append(f"  style {sid} {style}")
    lines.append("  style V fill:#2a2724,stroke:#938b80,color:#ece8e2")

    return "\n".join(lines)
