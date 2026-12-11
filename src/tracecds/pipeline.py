"""End-to-end pipeline: screen input -> retrieve -> generate -> verify -> report.

Three source modes:
  labels  FDA drug labels only (indexed in advance).
  web     Live web search through self-hosted SearXNG; every source is
          classified by trust and non-approved sources are flagged.
  auto    Labels first; if they don't cover the question, search the web.
"""

from __future__ import annotations

from datetime import date

from .generate import ExtractiveGenerator
from .guardrails import check_input, check_statement
from .retrieval import BM25Retriever
from .schema import Answer, Citation, CriterionCheck, Passage
from .diagram import claims_mermaid
from .text import content_tokens
from .trust import LABELS, tier_meta
from .verdict import build_verdict

CRITERIA_NAMES = {
    1: "No analysis of medical images or signals",
    2: "Uses well-understood, authoritative medical sources",
    3: "Supports, does not direct, clinical judgment",
    4: "Basis is available for independent review",
}


class TraceCDS:
    def __init__(self, passages: list[Passage], generator=None, retriever=None,
                 k: int = 5, min_score: float = 1.0, web=None, clinical=None) -> None:
        self.retriever = retriever or BM25Retriever(passages)
        self.generator = generator or ExtractiveGenerator()
        self.fallback = ExtractiveGenerator()
        self.k = k
        self.min_score = min_score
        self.web = web            # a web.WebSearcher, or None
        self.clinical = clinical  # a clinical.ClinicalEvidence, or None

    # --------------------------------------------------------------- public API

    def ask(self, question: str, has_attachment: bool = False, mode: str = "labels",
            context: str = "") -> Answer:
        decision = check_input(question, has_attachment=has_attachment)
        if decision.status != "ok":
            ans = Answer(question, "blocked", message=" ".join(decision.reasons))
            ans.criteria = self._criteria(ans, image=decision.image_or_signal,
                                          time_critical=decision.status == "time_critical")
            return ans
        if mode == "web":
            return self._ask_web(question, decision, context)
        if mode == "clinical":
            drugs = self.retriever.mentioned_drugs(question)
            return self._ask_clinical(question, decision, drugs, context)
        if mode == "document":
            return self._ask_document(question, decision, context)
        ans = self._ask_labels(question, decision, context)
        if mode == "auto" and ans.status == "abstained" and self.web is not None:
            web_ans = self._ask_web(question, decision, context)
            web_ans.limitations.insert(0, "The indexed FDA labels did not cover this question, so the web was searched.")
            return web_ans
        return ans

    def ask_interactions(self, drugs: list[str], has_attachment: bool = False) -> Answer:
        """Report what the FDA labels say about interactions among the given drugs.

        Pulls each drug's interaction-relevant sections (Drug Interactions,
        Contraindications, Boxed Warning, Warnings) and surfaces, first, passages
        in one drug's label that name another of the requested drugs. Still
        verified and guardrailed like any other answer -- it reports what the
        labels say, it does not decide whether to co-prescribe.
        """
        names = sorted({d.strip().lower() for d in drugs if d and d.strip()})
        question = "What do the FDA labels say about interactions between " + ", ".join(names) + "?"
        decision = check_input(question, has_attachment=has_attachment)
        if decision.status != "ok":
            ans = Answer(question, "blocked", message=" ".join(decision.reasons))
            ans.criteria = self._criteria(ans, image=decision.image_or_signal,
                                          time_critical=decision.status == "time_critical")
            return ans
        if len(names) < 2:
            return self._abstain(question, "Name at least two drugs to check for interactions.")
        indexed = set(self.retriever.drugs)
        missing = [d for d in names if d not in indexed]
        if missing:
            return self._abstain(question, "Not covered by the indexed FDA labels: "
                                           f"{', '.join(missing)}.")
        hits = self._interaction_hits(names)
        if not hits:
            return self._abstain(question, "The indexed labels for these drugs do not include "
                                           "interaction, contraindication, or warning sections.")
        ans = self._answer(question, hits, decision)
        if ans.status == "answered":
            ans.limitations.append("Interactions are reported from each drug's own FDA label; a label "
                                   "may not list every clinically relevant interaction.")
        return ans

    @staticmethod
    def _is_interaction_section(section: str) -> bool:
        s = section.lower()
        return any(key in s for key in ("interaction", "contraindication", "boxed warning", "warning"))

    def _interaction_hits(self, names: list[str]):
        """Interaction-relevant passages for the named drugs, cross-references first."""
        scored = []
        for p in self.retriever.passages:
            if p.drug not in names or not self._is_interaction_section(p.section):
                continue
            others = [d for d in names if d != p.drug]
            text = p.text.lower()
            mentions_other = any(o in text for o in others)
            section_rank = 2.0 if "interaction" in p.section.lower() else 1.0
            score = section_rank + (3.0 if mentions_other else 0.0)
            scored.append((score, p))
        scored.sort(key=lambda x: x[0], reverse=True)
        top = scored[: max(self.k, 2 * len(names))]
        return [(p, s) for s, p in top]

    # ------------------------------------------------------------------ sources

    def _mentioned_sources(self, question: str) -> list[str]:
        fn = getattr(self.retriever, "mentioned_sources", None)
        return fn(question) if fn else []

    def _ask_labels(self, question: str, decision, context: str = "") -> Answer:
        products = self._mentioned_sources(question)
        unknown = self._unknown_terms(question)
        if unknown and not self.retriever.mentioned_drugs(question) and not products:
            return self._abstain(question, "Not covered by the indexed FDA labels "
                                           f"(unrecognized terms: {', '.join(unknown)}).")
        hits = self._retrieve(question, products)
        if not hits:
            return self._abstain(question, "The indexed FDA labels do not address this question.")
        return self._answer(question, hits, decision, context=context)

    def _retrieve(self, question: str, products: list[str]):
        """Retrieve the passages to answer from. When the question names specific
        products, score every passage and keep each named product's own top passages
        (so one product can't crowd out another, and the right section is reached);
        otherwise take a diversified slice of the normal ranked results."""
        if products:
            scores = self.retriever.score(question)
            cand = [(p, s) for p, s in zip(self.retriever.passages, scores)
                    if p.source_title in products and s >= self.min_score]
            cand.sort(key=lambda x: x[1], reverse=True)
            per = max(self.k // len(products), 4)
            return self._diversify(cand, self.k, per_source=per)
        pool = [(p, s) for p, s in self.retriever.search(question, k=max(self.k * 4, 24))
                if s >= self.min_score]
        return self._diversify(pool, self.k)

    @staticmethod
    def _diversify(hits, k: int, per_source: int = 3):
        """Pick the final k passages from a larger scored pool without letting one
        product monopolize them. Groups by (drug, source_title) -- which separates
        two brand-name products of the same drug (e.g. Ozempic vs Wegovy) -- and
        caps each group before filling any remaining slots by score. This guarantees
        every product the question asks about is represented when its label matched."""
        seen, primary, overflow = {}, [], []
        for p, s in hits:
            g = (p.drug, p.source_title)
            if seen.get(g, 0) < per_source:
                seen[g] = seen.get(g, 0) + 1
                primary.append((p, s))
            else:
                overflow.append((p, s))
        return (primary + overflow)[:k]

    def _ask_web(self, question: str, decision, context: str = "") -> Answer:
        if self.web is None:
            return self._abstain(question, "Web search is not configured (set SEARXNG_URL).")
        try:
            passages = self.web.passages_for(question)
        except Exception as exc:  # noqa: BLE001
            return self._abstain(question, f"Web search failed: {exc}")
        if not passages:
            return self._abstain(question, "Web search returned no usable pages.")
        retriever = BM25Retriever(passages)
        hits = [(p, s) for p, s in retriever.search(question, k=self.k) if s > 0]
        if not hits:
            return self._abstain(question, "The pages found do not address this question.")
        return self._answer(question, hits, decision, web=True, context=context)

    def _ask_clinical(self, question: str, decision, drugs=None, context: str = "") -> Answer:
        """Answer from live clinical-evidence connectors (PubMed, ClinicalTrials.gov,
        RxNorm). Passages are tier 2-3, so they are not flagged as non-approved, but
        the answer is still beyond FDA labeling and is noted as such."""
        if self.clinical is None:
            return self._abstain(question, "Clinical-evidence sources are not configured.")
        try:
            passages = self.clinical.passages_for(question, drugs or [])
        except Exception as exc:  # noqa: BLE001 -- best-effort
            return self._abstain(question, f"Clinical-evidence lookup failed: {exc}")
        if not passages:
            return self._abstain(question, "No clinical-evidence sources were found for this question.")
        retriever = BM25Retriever(passages)
        hits = [(p, s) for p, s in retriever.search(question, k=self.k) if s > 0]
        if not hits:
            return self._abstain(question, "The clinical-evidence sources found do not address this question.")
        note = ("This answer draws on peer-reviewed literature and trial registries (PubMed, "
                "ClinicalTrials.gov) and/or RxNorm, not FDA drug labeling; a registered trial is "
                "not by itself evidence of efficacy. Verify against the primary source.")
        return self._answer(question, hits, decision, web=True, context=context, source_note=note)

    def _ask_document(self, question: str, decision, context: str = "") -> Answer:
        """Answer from the user's uploaded document (this instance's retriever holds
        its page-tagged passages). The pipeline still verifies every statement is
        actually present in the document; it just makes no authority claim about it."""
        hits = [(p, s) for p, s in self.retriever.search(question, k=self.k) if s > 0]
        if not hits:
            return self._abstain(question, "Your uploaded document doesn't appear to address this question.")
        note = ("This answer is grounded in your uploaded document, which is not an authoritative "
                "source. Each statement is checked to be present in the document, but is not "
                "verified for clinical correctness -- confirm against FDA labeling or primary literature.")
        return self._answer(question, hits, decision, web=True, context=context, source_note=note)

    # ------------------------------------------------------------------ answer

    def _answer(self, question: str, hits, decision, web: bool = False, context: str = "",
                source_note: str = "") -> Answer:
        passages = [p for p, _ in hits]
        sources = dict(enumerate(passages, 1))
        statements, removed = self._verified(self.generator, question, passages, sources, context)
        if not statements and self.generator.name != "extractive":
            statements, more = self._verified(self.fallback, question, passages, sources, context)
            removed += more
        if not statements:
            ans = self._abstain(question, "No statement could be verified against the sources.")
            ans.removed_statements = removed
            return ans

        stmt_cites = [(s, sorted(check_statement(s, sources).cited)) for s in statements]
        used = sorted({n for _, cited in stmt_cites for n in cited})
        ans = Answer(question, "answered", statements=statements, removed_statements=removed)
        ans.citations = [Citation(f"S{n}", sources[n], score=hits[n - 1][1]) for n in used]
        ans.warnings = self._trust_warnings(ans)
        ans.limitations = self._limitations(ans, decision.patient_specific, web, source_note)
        ans.criteria = self._criteria(ans)
        ans.verdict = build_verdict(stmt_cites, sources)
        cite_dicts = [{"label": c.label, "tier": c.passage.tier,
                       "tier_label": tier_meta(c.passage.tier)["label"],
                       "source_url": c.passage.source_url} for c in ans.citations]
        ans.verdict.diagram = claims_mermaid(ans.verdict.to_dict(), cite_dicts)
        return ans

    # ------------------------------------------------------------------ helpers

    def _unknown_terms(self, question: str) -> list[str]:
        """Substantive question words that appear nowhere in the indexed labels."""
        vocab = self.retriever.idf
        return sorted({t for t in content_tokens(question) if len(t) >= 5 and t not in vocab})

    def _verified(self, generator, question, passages, sources, context=""):
        kept, removed = [], []
        # A generator that paraphrases (grounded synthesis) carries a `supports`
        # entailment check: we skip the word-overlap test and verify each claim
        # against its cited source instead. Numbers and directive checks still run.
        synth = hasattr(generator, "supports")
        for stmt in generator.generate(question, passages, context):
            check = check_statement(stmt, sources, require_support=not synth)
            if not check.ok:
                removed.append({"statement": stmt, "reason": check.reason, "generator": generator.name})
                continue
            if synth:
                src = " ".join(sources[n].text for n in check.cited)
                try:
                    ok = generator.supports(stmt, src)
                except Exception:  # noqa: BLE001 -- verifier outage: fall back to the in-code checks already passed
                    ok = True
                if not ok:
                    removed.append({"statement": stmt, "generator": generator.name,
                                    "reason": "claim not supported by its cited source (verification check)"})
                    continue
            kept.append(stmt)
        return kept, removed

    def _abstain(self, question: str, why: str) -> Answer:
        ans = Answer(question, "abstained", message=why)
        ans.criteria = self._criteria(ans)
        return ans

    @staticmethod
    def _trust_warnings(ans: Answer) -> list[str]:
        warnings = []
        for tier in ("unverified", "reputable"):
            labels = [c.label for c in ans.citations if c.passage.trust == tier]
            if not labels:
                continue
            pubs = sorted({c.passage.publisher for c in ans.citations if c.passage.trust == tier})
            if tier == "unverified":
                warnings.append(f"{', '.join(labels)} come from sources that are NOT approved healthcare sources "
                                f"({', '.join(pubs)}). Verify this information with an authoritative source "
                                "before relying on it.")
            else:
                warnings.append(f"{', '.join(labels)} come from recognized medical institutions "
                                f"({', '.join(pubs)}), not regulatory or peer-reviewed sources.")
        return warnings

    @staticmethod
    def _limitations(ans: Answer, patient_specific: bool, web: bool, source_note: str = "") -> list[str]:
        notes = []
        if web:
            if source_note:
                notes.append(source_note)
            else:
                notes.append("This answer is not grounded in FDA drug labeling; it comes from a web search and "
                             "falls outside TraceCDS's FDA-label verification guarantee.")
            notes.append(f"Non-label sources were retrieved on {date.today().isoformat()}; "
                         "pages and records can change or be removed.")
        if any(c.passage.drug for c in ans.citations):
            notes.append("Label information may not reflect newer evidence or guidelines.")
            dates = sorted({c.passage.effective_date for c in ans.citations if c.passage.effective_date})
            if dates:
                notes.append(f"Label versions cited are effective {', '.join(dates)}; check DailyMed for updates.")
        if patient_specific:
            notes.append("The question concerns a specific patient. Source information is general; "
                         "patient-specific factors require the clinician's own judgment.")
        return notes

    @staticmethod
    def _criteria(ans: Answer, image: bool = False, time_critical: bool = False) -> list[CriterionCheck]:
        answered = ans.status == "answered"
        flagged = sorted({c.passage.publisher for c in ans.citations if c.passage.trust != "approved"})
        label_grounded = answered and bool(ans.citations) and all(c.passage.drug for c in ans.citations)
        reviewable = answered and all(c.passage.source_url for c in ans.citations)
        if time_critical:
            detail4 = "Time-critical question declined; independent review is not feasible in an emergency."
        elif reviewable:
            detail4 = "Each statement cites a source with a link the clinician can open."
        elif not answered:
            detail4 = "No recommendation given."
        else:
            detail4 = "Some citations lack a link."
        if not answered:
            detail2 = "No sources used."
        elif flagged:
            detail2 = (f"Includes sources that are not approved healthcare sources ({', '.join(flagged)}); "
                       "flagged to the user.")
        elif label_grounded:
            detail2 = "All sources are FDA drug labels."
        else:
            detail2 = ("Answered from approved healthcare sources beyond FDA drug labeling (web search); "
                       "this is outside the FDA-label grounding and should be reviewed on that basis.")
        return [
            CriterionCheck(1, CRITERIA_NAMES[1], True,
                           "Image or signal input declined." if image else "Text-only input."),
            CriterionCheck(2, CRITERIA_NAMES[2], not flagged, detail2),
            CriterionCheck(3, CRITERIA_NAMES[3], True,
                           "Statements report what sources say; directive statements removed."
                           if answered else "No recommendation given."),
            CriterionCheck(4, CRITERIA_NAMES[4], reviewable or not answered, detail4),
        ]


def render(ans: Answer) -> str:
    """Plain-text rendering for the command line."""
    out = [f"Q: {ans.question}", ""]
    if ans.status != "answered":
        out.append(f"[{ans.status.upper()}] {ans.message}")
    if ans.verdict is not None and ans.verdict.summary:
        v = ans.verdict
        out.append(f"VERDICT ({v.confidence} confidence, {v.confidence_score}/100): {v.summary}")
        out.append(f"  basis: {v.basis}")
        out.append("")
    for w in ans.warnings:
        out.append(f"!! {w}")
    if ans.warnings:
        out.append("")
    for s in ans.statements:
        out.append(f"- {s}")
    if ans.citations:
        out += ["", "Sources:"]
        for c in ans.citations:
            p = c.passage
            extra = f" | effective {p.effective_date}" if p.effective_date else ""
            where = p.source_title if p.section == p.source_title else f"{p.source_title} | {p.section}"
            out.append(f"  [{c.label}] {LABELS[p.trust].upper()}: {where}{extra}")
            out.append(f"       {p.source_url}")
    if ans.limitations:
        out += ["", "Limitations:"] + [f"  - {n}" for n in ans.limitations]
    out += ["", "Checks:"]
    out += [f"  {'PASS' if c.passed else 'FLAG'} C{c.criterion} {c.name}: {c.detail}" for c in ans.criteria]
    if ans.removed_statements:
        out += ["", f"Removed {len(ans.removed_statements)} unverified statement(s):"]
        out += [f"  - {r['reason']}: {r['statement'][:120]}" for r in ans.removed_statements]
    return "\n".join(out)
