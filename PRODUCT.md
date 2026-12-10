# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Primary: licensed healthcare professionals (clinicians, pharmacists) looking up drug
information and needing an answer they can verify against an authoritative source, not
just trust. Secondary: developers integrating the capability via the HTTP API.

## Product Purpose

TraceCDS answers drug-information questions directly from FDA drug labeling. Every
statement it returns is quoted, cited to its specific label section and DailyMed, and
verified against that source before the user sees it. It exists to make AI drug-information
answers checkable rather than taken on faith, and to stay within FDA's non-device clinical
decision support (CDS) criteria. Success: a clinician can walk any statement back to the
exact label passage behind it.

## Positioning

Traceability enforced in code. Unlike a general LLM assistant, every answer links to the
FDA label passage it came from; directive clinical language and unsourced numbers are
stripped by guardrails that run on every answer (not by prompting alone); and the whole
stack is open source and self-hostable. The product's defensible core is the "trace" — the
verifiable path from each statement to its source — plus the in-code FDA non-device
guardrails (criteria C1–C4).

## Operating Context

Used by health professionals at the point of information need and by researchers. Source
material is the FDA structured product labeling (openFDA / DailyMed). When a question is not
covered by labels, a trust-checked web fallback can answer, clearly flagged as outside the
FDA-label guarantee. The product is a research prototype — explicitly not for clinical use
and not a medical device; this disclaimer is a required, permanent part of every surface.

## Capabilities and Constraints

- Retrieval over FDA label passages; research architecture is hybrid (BM25 + dense bge-m3,
  cross-encoder reranked), with BM25 as the dependency-free deployed path.
- Live openFDA lookup for drugs not pre-indexed.
- Answers written by an open-weight model (NVIDIA Nemotron via the hosted DeepInfra API), or
  a quote-only mode that runs no model at all; self-hostable against an OpenAI-compatible
  server (Ollama, vLLM).
- In-code guardrails: every statement cites its source; numbers must appear in the cited
  label; directive language removed; sources ranked by trust; abstains when nothing is
  verifiable; label tables preserved.
- HTTP API (bearer-token auth); free key by emailing admin@tracecds.com.
- License: Apache-2.0. Research prototype — not for clinical use, not a medical device.

## Brand Commitments

- Name: TraceCDS. Domain: tracecds.com (chat at chat.tracecds.com).
- Built and maintained by Emmanuel Balogun (Statesboro, GA); a named, human maker is part of
  the story and may appear on marketing surfaces.
- The "trace" concept — every answer traceable to its source — is the core brand idea and
  should remain legible in the identity.
- Required permanent disclaimer on every surface: research prototype, not for clinical use,
  not a medical device; informational support for healthcare professionals, not a substitute
  for professional judgment.
- Brand personality (user-set, this rebrand): clinical and authoritative — precise,
  evidence-first, trustworthy; reads like a serious medical/regulatory-grade tool.
- Direction (user-set, this rebrand): full rebrand — the prior warm editorial-clinical look
  is evidence/anti-reference only, not authority over the new world.

## Evidence on Hand

- Compliance suite (31 questions, same model, same questions): routed through TraceCDS, 0
  directive statements and 100% of statements cited; the same model unaided produced 6%
  directive statements with 0% citations. Report:
  docs/compliance_results.md (repo).
- Open-source repository: github.com/bigsleeme/trace-cds (Apache-2.0).
- Built on the maintainer's peer-reviewed RAG research.
- Real worked example available (metformin contraindications, quoted from the FDA label with
  S1/S2 citations to label sections + DailyMed and C1–C4 criteria checks).
- No customers, benchmarks against competitors, pricing, or testimonials exist; future work
  must not fabricate them.

## Product Principles

- Traceable by default: every statement carries the path back to its source.
- Verified in code, not promised in prose: guardrails run on every answer.
- The clinician stays in control: the product reports what the label says; it never directs
  care.
- Open and auditable: the method is inspectable and self-hostable, so no one has to take the
  product's word for it.
- Honest about boundaries: web-fallback and prototype status are stated, never hidden.

## Accessibility & Inclusion

Audience is working health professionals; text must meet WCAG AA contrast and remain legible
at a glance, including dense citation/label content and small metadata.
