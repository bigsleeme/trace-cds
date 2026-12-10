"""Answer generators.

ExtractiveGenerator needs no model: it quotes the most relevant label
sentences with attribution. LLMGenerator asks a self-hosted open-source
language model to summarize the sources. Both are checked by the same guardrails afterward;
neither is trusted on its own.
"""

from __future__ import annotations

import json
import os
import re
import urllib.request

from .chunking import split_sentences
from .schema import Passage
from .text import content_tokens

SYSTEM_PROMPT = """You are a clinical drug-information assistant for healthcare professionals. Answer the
question using ONLY the numbered sources provided (FDA drug labeling or web pages).

How to answer:
- Answer the actual question directly, in your own words. You do not need to quote; synthesize across the
  sources and combine related facts into one clear statement instead of repeating near-duplicates.
- If the question covers more than one drug or product (for example two different brand-name products),
  answer for EACH one separately, and begin that line with the product's name so it is clear which is which.
- Report what the sources say, and attribute every statement: "The Ozempic label says...", "According to the
  Wegovy label...", "The source states...". Never phrase anything as an instruction or command to the reader
  (no "take", "administer", "give", "use", "avoid", "start", "stop"); describe what the label says to do, e.g.
  "The label says a missed dose should be administered within 5 days."
- Do NOT choose a treatment, set a dose for a specific patient, or make a diagnosis.
- Copy every number (doses, frequencies, thresholds, days, hours) exactly as it appears in the sources.
- End every statement with the tag(s) of the source(s) it came from, e.g. [S2], or [S1][S3] for more than one.
- If the sources do not cover part of the question, say so plainly for that part. If they do not address the
  question at all, reply with exactly: INSUFFICIENT
Return one statement per line, nothing else -- no preamble, no bullet characters, no markdown."""

_VERIFY_SYS = (
    "You check whether a SOURCE supports a CLAIM. Reply with exactly one word: YES or NO. "
    "Answer YES only if every fact, number, and condition in the CLAIM is stated in or directly "
    "implied by the SOURCE (the claim may paraphrase or combine the source's wording). Answer NO if "
    "the claim adds, changes, or contradicts anything, or states something the source does not contain.")

FOLLOWUP_NOTE = (
    "\n\nThis question is a follow-up in an ongoing conversation. Use the conversation so far ONLY "
    "to understand what the latest question refers to (resolve words like 'it', 'that', 'the dose', "
    "'those patients') and to avoid repeating statements you already gave. You may open with a brief "
    "connective phrase, but every statement must still be supported by and cite the numbered sources "
    "below -- never rely on the conversation for facts. If the sources do not cover the follow-up, "
    "reply exactly: INSUFFICIENT")


def format_sources(passages: list[Passage]) -> str:
    from .trust import tier_meta
    return "\n\n".join(
        f"[S{i}] {p.source_title} - {p.section} "
        f"({p.publisher or 'source'}; tier {int(p.tier)} {tier_meta(p.tier)['label']}):\n{p.text}"
        for i, p in enumerate(passages, 1))


def attribution(p: Passage) -> str:
    """Who is speaking: 'the metformin label (Contraindications)' or 'fda.gov (Page title)'."""
    if p.drug:
        return f"the {p.drug} label ({p.section})"
    title = p.source_title.replace('"', "'").replace("(", "").replace(")", "")[:90]
    return f"{p.publisher} ({title})" if title and title != p.publisher else p.publisher


class ExtractiveGenerator:
    """Select and attribute the source sentences that best match the question."""

    name = "extractive"

    def __init__(self, max_statements: int = 4, per_passage: int = 2) -> None:
        self.max_statements = max_statements
        self.per_passage = per_passage

    def generate(self, question: str, passages: list[Passage], context: str = "") -> list[str]:
        # Quote mode ignores conversation context: it only ever quotes source sentences.
        q = set(content_tokens(question))
        candidates: list[tuple[float, int, str]] = []
        for i, p in enumerate(passages, 1):
            if p.is_table:
                stmt = self._table_statement(q, p, i)
                if stmt:
                    candidates.append(stmt)
                continue
            scored = []
            for sent in split_sentences(p.text):
                toks = set(content_tokens(sent))
                if len(toks) < 4:
                    continue
                scored.append((len(q & toks) / (len(q) or 1) + 0.01 * (len(passages) - i), sent))
            scored.sort(reverse=True)
            for score, sent in scored[: self.per_passage]:
                if score > 0.05:
                    quote = sent.replace('"', "'")
                    candidates.append((score, i, f'According to {attribution(p)}: "{quote}" [S{i}]'))
        candidates.sort(key=lambda c: c[0], reverse=True)
        return [c[2] for c in candidates[: self.max_statements]]

    @staticmethod
    def _table_statement(q: set[str], p: Passage, i: int) -> tuple[float, int, str] | None:
        """Quote the table rows that best match the question, labeled by column."""
        lines = p.text.splitlines()
        rows = [ln for ln in lines if ln.startswith("|")]
        caption = " ".join(ln for ln in lines if ln and not ln.startswith("|")).strip()
        if len(rows) < 3:
            return None
        cells = lambda ln: [c.strip() for c in ln.strip().strip("|").split(" | ")]  # noqa: E731
        header, body = cells(rows[0]), [cells(r) for r in rows[2:]]
        table_hit = len(q & set(content_tokens(p.text)))
        if not table_hit:
            return None
        scored = sorted(body, key=lambda r: len(q & set(content_tokens(" ".join(r)))), reverse=True)
        chosen = scored[:2] if len(body) > 2 else body
        quoted = "; ".join(", ".join(f"{h}: {c}" for h, c in zip(header, r) if c) for r in chosen)
        quoted = quoted.replace('"', "'")
        where = attribution(p)[:-1] + (f", {caption})" if caption else ")") if p.drug else attribution(p)
        return (table_hit / (len(q) or 1) + 0.25, i, f'According to {where}: "{quoted}" [S{i}]')


class LLMGenerator:
    """Summarize sources with a self-hosted open-source LLM.

    Talks to any OpenAI-compatible endpoint served by open-source software:
    Ollama (default, http://localhost:11434/v1), vLLM, or the llama.cpp server.
    Default model: BioMistral-7B-DARE (Apache 2.0), a medically domain-adapted
    Mistral merge, pulled straight from Hugging Face via Ollama's hf.co support.
    A smaller domain model follows the strict output format (citations, no
    directive language) less reliably than a larger general instruct model --
    the ExtractiveGenerator fallback in pipeline.py exists precisely to cover
    that gap, not as a sign something is broken.
    """

    name = "llm"
    DEFAULT_URL = "http://localhost:11434/v1"
    DEFAULT_MODEL = "hf.co/mradermacher/BioMistral-Instructv0.2-7B-DARE-GGUF:Q4_K_M"

    def __init__(self, base_url: str | None = None, model: str | None = None, timeout: int = 180) -> None:
        self.base_url = (base_url or os.getenv("TRACECDS_LLM_URL") or self.DEFAULT_URL).rstrip("/")
        self.model = model or os.getenv("TRACECDS_MODEL") or self.DEFAULT_MODEL
        self.api_key = os.getenv("TRACECDS_LLM_API_KEY", "not-needed")
        self.timeout = timeout

    def available(self) -> bool:
        """True if the LLM server answers."""
        try:
            req = urllib.request.Request(f"{self.base_url}/models",
                                         headers={"authorization": f"Bearer {self.api_key}"})
            with urllib.request.urlopen(req, timeout=3):
                return True
        except Exception:  # noqa: BLE001
            return False

    def complete(self, system: str, user: str) -> str:
        body = {"model": self.model, "temperature": 0,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        req = urllib.request.Request(
            f"{self.base_url}/chat/completions", data=json.dumps(body).encode(), method="POST",
            headers={"content-type": "application/json", "authorization": f"Bearer {self.api_key}"})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            data = json.loads(resp.read().decode())
        text = data["choices"][0]["message"]["content"] or ""
        return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()  # reasoning models

    def supports(self, claim: str, source_text: str) -> bool:
        """Entailment check: does the cited source support this (possibly paraphrased) claim?
        Lets grounded synthesis pass while still catching anything the source does not back."""
        claim = re.sub(r"\[S\d+\]", "", claim).strip()
        user = (f"SOURCE:\n{source_text[:4000]}\n\nCLAIM:\n{claim}\n\n"
                "Does the SOURCE support the CLAIM? Answer YES or NO.")
        return self.complete(_VERIFY_SYS, user).strip().upper().startswith("Y")

    def generate(self, question: str, passages: list[Passage], context: str = "") -> list[str]:
        system = SYSTEM_PROMPT + (FOLLOWUP_NOTE if context else "")
        convo = f"Conversation so far:\n{context}\n\n" if context else ""
        text = self.complete(system, f"{convo}Sources:\n{format_sources(passages)}\n\nQuestion: {question}")
        if text.strip().upper().startswith("INSUFFICIENT"):
            return []
        lines = [re.sub(r"^\s*[-*\d.)]+\s*", "", ln).strip() for ln in text.splitlines()]
        return [ln for ln in lines if ln]
