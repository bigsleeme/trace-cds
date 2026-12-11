# TraceCDS — Upgrade Decisions Log

_Records where the implementation diverges from TRACECDS_UPGRADE_PLAN.md and why._
_Append-only; newest at the bottom of each section._

## Divergences from the plan (decided during Step 0)

### D1 — Keep the custom chat frontend (not Gradio)
The plan and the stale docker-compose comment mention Gradio. The app already ships a
custom FastAPI + static `chat/` UI with history. We keep it; it's better suited to the
tiered-source / verdict rendering the plan wants. No migration to Gradio.

### D2 — Retrieval: decide vector store before Phase 2 (open)
Plan assumes Qdrant. Reality: BM25 over `data/corpus.jsonl`, dense disabled for RAM.
Options: (a) keep BM25 + add connectors as JSONL ingestion; (b) adopt **Qdrant Cloud free
tier** (hosted, no local RAM) with a free hosted embedding API. Blocking decision — see
Open Questions Q2.

### D3 — Ensemble is a cost/latency change, gated on provider keys (open)
Moving from 1 LLM call to 3 answer models + 1 verdict model is ~4× tokens/query and needs
OpenRouter + NVIDIA keys. We will build the ensemble behind a feature flag
(`TRACECDS_ENSEMBLE=0/1`) so the single-model path keeps working and the ensemble is opt-in
per deployment. Model IDs in the plan are placeholders and MUST be confirmed live. See Q1.

### D4 — 5-tier trust extends the existing 3-tier, not a rewrite
`trust.py` already maps domains → {approved, reputable, unverified}. We extend to the plan's
tier 1–5 in `config/source_tiers.yaml`, keep backward-compatible string labels, and carry
both an integer `tier` and a human label on `Passage`. Touches `schema.py`, guardrails, UI.

### D5 — Deployment stays on the Mac for now (open)
Live runs on this Mac via launchd + Cloudflare and works. Plan Phase 1 ("move off the
laptop", Docker→Oracle Free ARM) is a disruptive migration. Proposal: treat Phase 1 as
**optional/last**, not first — do the feature work against the running Mac service, and only
containerise for cloud once features stabilise. See Q3.

### D6 — Adapted phase ordering (proposed)
The plan's Phase 1 (move off laptop) is deferred. Suggested value-first order that doesn't
break the live service and minimises new spend until approved:

1. **Step 0** (this) — map + docs. ✅
2. **Tiers & provenance** (plan Phase 2, no new providers): 5-tier `source_tiers.yaml`,
   `Passage` gets integer tier + `retrieved_date` + `page`; UI tier badges + hover sentence.
3. **New source connectors** (plan Phase 2): PubMed E-utilities, ClinicalTrials.gov, RxNorm,
   EMA — all free, keyless or free-key. Ingest as tiered passages.
4. **Verdict + confidence** (plan Phase 3) behind `TRACECDS_ENSEMBLE` flag; single-model
   verdict first (cheap), multi-model ensemble when keys/budget approved.
5. **Exports** (plan Phase 5): copy-with-citations now; PDF/DOCX/CSV/BibTeX next.
6. **Diagrams** (plan Phase 4), **Document upload** (Phase 6), **Phase 7 extras**,
   **Phase 8 eval**, **containerise/cloud** (old Phase 1) — later.

## Owner decisions (2026-12-10)

- **Q1 — Answer engine → Single model + verdict layer.** Keep the single DeepInfra Nemotron
  model; build the verdict / tier / confidence / conflict logic around it. **No multi-model
  ensemble, no new provider keys for now.** (Ensemble may come later behind a flag.)
- **Q2 — Retrieval → Keep BM25 + add sources.** No Qdrant. New connectors (PubMed,
  ClinicalTrials.gov, RxNorm, EMA) ingest as tiered passages into the JSONL corpus.
- **Q3 — Deployment → stay on the Mac, feature-first.** Containerise/cloud deferred to the end.
- **Start order → (1) 5-tier sources + tier badges** [in progress], then connectors, then
  verdict+confidence (single-model), then exports.
- **Q4 — `scanner/`** still open (triage later; not blocking).

## Build log

### 2026-12-10 — Increment 1: 5-tier trust system ✅ DONE
Extended `trust.py` (3 string tiers) → **5 integer tiers** via `config/source_tiers.yaml`
(editable, with a built-in fallback so the service never depends on the file parsing).
Backward-compatible legacy string (approved/reputable/unverified) is **derived from the
integer tier**: tiers 1–3 → approved, 4 → reputable, 5 → unverified.

Changes:
- `config/source_tiers.yaml` — domain → tier map (unknown → 5). PyYAML available in venv.
- `trust.py` — `tier_of(url)`, `tier_meta(tier)`, `legacy_label`, `classify` (derived); `.edu` → tier 3.
- `schema.py` — `Passage.tier:int=1`, `retrieved_date`, `page`; `Answer.to_dict` adds `tier_label`.
- `sources.py` — label passages tagged tier 1 + retrieved_date.
- `web.py` — web passages tagged `tier_of(url)`; ranking now sorts by tier.
- `generate.py` — passage context shows "tier N <label>" to the model (helps future verdict).
- `app.py` — Sources list renders a 5-step `.tier-N` badge with hover description; V1 API exposes `tier` + `tier_label`.
- `chat/style.css` — `.tier-1..5` colour ramp (green→red); bumped `style.css?v=7`.
- Tests: updated `test_web.py::test_trust_tiers` to the 5-tier semantics; fixed pre-existing
  `ScriptedLLM.generate` signature (missing `context`). **27 passed, 3 skipped.**

Verified live: label answers show tier-1 Regulatory; web-only answers show tier-2 Clinical
evidence; hover descriptions present. Service healthy, web+llm available.

### 2026-12-10 — Increment 2: clinical-evidence connectors ✅ DONE
New `src/tracecds/clinical.py` with `ClinicalEvidence`:
- **PubMed** (E-utilities esearch + efetch XML) → tier 2 passages with abstracts + PMID links.
- **ClinicalTrials.gov** (API v2) → tier 2 passages (title, status, conditions, interventions, summary).
- **RxNorm / RxNav** → one tier 3 normalization passage (ingredient, brands, dose forms).
- Keyless; optional `NCBI_API_KEY`. Network I/O behind `_fetch_text`/`_fetch_json` for tests.
- **Best-effort by design:** no import-time ping (avoids the "capability disabled at startup"
  class of bug); any connector failure yields no passages instead of raising.

Wiring:
- `TraceCDS(..., clinical=...)`; new public `ask(mode="clinical")` and `_ask_clinical`.
- `app.py` auto path now falls through **labels → clinical evidence → web** (clinical is more
  authoritative than general web). `TRACECDS_DISABLE_CLINICAL=1` turns it off.
- `_answer`/`_limitations` take a `source_note` so clinical answers carry an accurate caveat
  (peer-reviewed/trial-registry, "a registered trial is not evidence of efficacy").
- Tier 2 maps to legacy "approved", so clinical evidence is NOT flagged as non-approved, but
  the answer is still marked as beyond FDA labeling.

Tests: `tests/test_clinical.py` (stubbed HTTP) — PubMed/trials/RxNorm parsing, resilience,
pipeline clinical mode. Live smoke test against the real APIs passed. **33 passed, 3 skipped.**
Verified live: a psilocybin/TRD question (no FDA label) answered from 10 PubMed sources with
tier-2 badges and the clinical caveat.

**EMA deferred (D7):** EMA has no free openFDA-equivalent JSON API; its product information is
PDF/HTML per-medicine. Adding it means scraping EMA medicine pages — out of scope for this
increment. Noted here per the plan's "pick the closest alternative / record it" rule.

Added deps/vars: `PyYAML>=6` (requirements.txt); `NCBI_API_KEY`, `TRACECDS_DISABLE_CLINICAL` (.env.example).

### 2026-12-10 — Increment 3: verdict + confidence layer (single-model) ✅ DONE
Per owner decision Q1 (single model + verdict layer, no ensemble), the verdict is **computed
in code** from statements that already passed the pipeline's entailment + citation checks — no
extra LLM call, no new claim introduced. Deterministic and reproducible (the EB-2 "documentable"
property: the same answer always scores the same).

New `src/tracecds/verdict.py`:
- `Verdict` / `ClaimVerdict` dataclasses + pure `build_verdict(stmt_cites, sources)`.
- Each verified statement → a claim tagged with its **best (lowest) supporting tier**. Tier 1–3
  → `supported`; tier 4–5 → `unverified` (surfaced in a separate panel).
- `summary` = the first supported claim verbatim (a verified statement, never newly written).
- `confidence_score` (0–100): `0.6·weight(best) + 0.4·weight(worst)` + corroboration bonus
  (≥3 distinct sources +8, 2 +4) − 8 if any unverified claim. Bands: ≥80 high, ≥55 moderate, else low.
- `basis` string explains the score in plain language (shown as the pill tooltip).

Wiring:
- `pipeline._answer` computes per-statement citations once and attaches `ans.verdict`.
- `schema.Answer.verdict` + `to_dict()` serialization; `pipeline.render` shows a verdict line.
- `app.py`: verdict banner (confidence-coloured left border + pill + summary + basis),
  "Not confirmed by an authoritative source" panel for unverified claims, conflicts panel
  (renders only when non-empty). V1 API gains `V1Verdict` / `V1Claim` and `verdict` on the response.
- `chat/style.css`: `.verdict`, `.conf-*`, `.uv-block`, `.conflict-block`; bumped `style.css?v=8`.

Tests: `tests/test_verdict.py` (6) — tier→status, confidence bands, best-tier dominance,
determinism, empty case, pipeline attaches verdict + API round-trip. **39 passed, 3 skipped.**
Verified live: metformin/sertraline label answers show a green "High confidence · 100/100"
banner; psilocybin clinical answer scores high on 7 corroborating tier-2 sources. No console errors.

**Conflicts panel is wired but not yet populated** — reliable code-only conflict detection
(numeric/directional disagreement between sources) is deferred; tier-spread caveats are already
covered by `warnings`. The `models_agreeing` field is omitted in the single-model config (returns
when the ensemble lands behind `TRACECDS_ENSEMBLE`, D3).

**Next:** Increment 4 — exports (copy-with-citations now; PDF/DOCX/CSV/BibTeX next), per D6.

### 2026-12-11 — Increment 4: answer exports ✅ DONE
New `src/tracecds/export.py` turns an `Answer.to_dict()` into shareable/citable files. Every
export carries the verdict + confidence, claims, full source list with tier + link, a
generated-on date, and the research-use disclaimer.
- **Text formats (stdlib only):** Markdown, JSON, CSV (sources with tiers), **BibTeX**, **RIS**
  (the last two for Zotero/Mendeley — the headline value for the research-practitioner audience).
- **Office formats (pure-Python, optional):** **DOCX** (python-docx), **XLSX** (openpyxl —
  3 sheets: Claims, Sources, Meta). Lazy-imported; `render_export` raises `ExportUnavailable`
  and the endpoint returns a clean 501 if the lib is missing. Both added to requirements.txt.
- **PDF deliberately not server-rendered:** WeasyPrint needs system libs (cairo/pango) we won't
  add to the live Mac service. Client-side browser print covers "Save as PDF" if needed. (Deferred.)

Wiring:
- `/api/ask` now also returns the structured `data` (`ans.to_dict()`) so the client can export
  without re-running the (non-deterministic, web-touching) query.
- New `POST /api/export` ({data, format}) streams the file with a tidy `tracecds-<slug>-<date>.<ext>`
  filename. `/api/config` advertises `export_formats` (probes docx/xlsx availability once).
- Chat UI: per-answer action bar — **Copy with citations** (client-side plain-text, clipboard with
  execCommand fallback) + **Export ▾** menu; answer `data` is stored per message and persisted so
  exports work on restored conversations too. `app.js?v=5`, `style.css?v=10`.

Tests: `tests/test_export.py` (9) — md/json/csv/bibtex/ris content, docx/xlsx are valid OOXML
(PK zip), dispatch + filename, unknown-format KeyError. **48 passed, 3 skipped.**
Verified live: all 7 formats download (BibTeX well-formed, DOCX/XLSX valid Office files);
export menu renders; `POST /api/export` → 200; no console errors.

**Next:** Increment 5 — diagrams (Mermaid built only from supported claims), per D6/Phase 4.

### 2026-12-11 — Increment 5: provenance diagrams (Mermaid) ✅ DONE
Plan Phase 4 is large (Mermaid, Cytoscape, RDKit, Graphviz, ECharts, 3Dmol, Mol*). The piece
that is **deterministic and fully traceable** — and so safe under the project's truthfulness
constraint — is a **provenance flowchart** built strictly from the already-supported claims:
verdict → each supported claim → its sources (tier-coloured, linking out). "Diagrams are built
only from supported claims, each node links to its source" is satisfied literally and in code.

New `src/tracecds/diagram.py`:
- `claims_mermaid(verdict, citations)` → Mermaid `flowchart TD`. Supported claims only; a claim
  with no resolvable source is skipped; unverified (tier 4-5) claims never appear.
- Source nodes link via `click … "<url>" _blank`; URLs are **validated to http/https in code**
  so a rendered click can't carry a `javascript:` URL. Labels are sanitized (strip `[S#]`, tags,
  quotes, truncate). Tier colour ramp matches the UI.
- `""` when there's nothing to draw.

Wiring:
- `Verdict.diagram` + `to_dict()["diagram_mermaid"]`; populated in `pipeline._answer` from the
  verdict + citation URLs/tiers. V1 API `V1Verdict.diagram_mermaid`.
- Markdown export embeds a ```mermaid block.
- Chat UI: collapsible "Provenance diagram" panel; Mermaid is **lazy-loaded from jsDelivr**
  (`mermaid@11` ESM) only when the panel is first opened (pages without an opened diagram never
  fetch the bundle); graceful fallback text if it can't render. `app.js?v=6`, `style.css?v=11`.

**Deferred (documented):** mechanism-of-action / dosing-timeline flowcharts (need an LLM step we
can't yet verify claim-by-claim), interaction **severity networks** (Cytoscape — needs severity
extraction), **chemical structures** (RDKit/PubChem) and **3D viewers** (3Dmol/Mol*/PDB) — all
need chemical-data connectors (PubChem CID / PDB) that are their own effort. ECharts adverse-event
charts need the openFDA FAERS endpoint. These come after the core answer pipeline is complete.

Tests: `tests/test_diagram.py` (6) — supported-only, clickable validated URLs, javascript: URL
rejected, empty cases, label sanitization, pipeline populates diagram. **54 passed, 3 skipped.**
Verified live: isotretinoin/metformin answers render the flowchart in-panel; no console errors.

**Next:** Increment 6 — document upload (plan Phase 6).

### 2026-12-11 — Increment 6: document upload (ask-your-document) ✅ DONE
Upload a PDF/DOCX/TXT and ask questions against it. Two adaptations to our reality:
- **No Qdrant** (Q2): the uploaded file's page-tagged chunks go into a per-request BM25 retriever
  (same engine as everywhere else), not a vector collection.
- **A user's document is NOT an authoritative source.** Its passages are tagged tier 5 / trust
  "unverified", publisher "your uploaded document (page N)". The pipeline still verifies every
  statement is actually present in the file (its grounding guarantee), but makes no authority
  claim: the answer carries a clear "not clinically verified — confirm against FDA labeling"
  limitation and the verdict surfaces the claims as unverified.

New `src/tracecds/documents.py`:
- `extract_passages(filename, bytes, doc_id)` → page-tagged Passages. PDF via **pypdf** (MIT,
  pure-Python — chose it over pdfminer.six, which pulls in Rust-built `cryptography`, and over
  PyMuPDF, which is AGPL). DOCX via python-docx (paragraphs + tables). TXT/MD via stdlib.
- Limits: 10 MB, allowed extensions only, 400 chunks max, overlapping ~1.1k-char chunks on
  sentence/paragraph boundaries. Encrypted PDF / scanned-only PDF → clear `DocumentError`.
- **OCR deferred** (Tesseract needs a system binary).

Wiring:
- `pipeline.ask(mode="document")` / `_ask_document` — retrieves from the doc and answers with the
  non-authoritative source_note.
- `app.py`: `POST /api/upload` (multipart) → ephemeral **in-memory** store (TTL 2 h, max 30 docs,
  evicted by age+count; never written to disk — "private, deleted after session"). Returns a
  patient-identifier warning. `/api/ask` accepts `upload_id`. `/api/config` advertises
  `upload_available` (`TRACECDS_DISABLE_UPLOAD=1` to turn off). Sources with no URL (uploads)
  render the page label instead of a broken link.
- Chat UI: paperclip attach button, upload chip, one-time patient-identifier warning as a system
  note, `upload_id` threaded into asks. `app.js?v=7`, `style.css?v=13`.
- **Bug fixed along the way:** author `display:flex/inline-flex` rules beat the UA `[hidden]`
  rule, so a `hidden` chip/attach button still showed. Added a global `[hidden]{display:none!important}`.

**Deferred (documented):** fact-check mode (extract each drug claim, mark supported/contradicted
against labels — needs claim extraction we can't yet verify cheaply) and translate (Phase 6.4-6.5).

Tests: `tests/test_documents.py` (7) — txt/docx extraction + tier-5 tagging, unsupported/empty/
no-text rejection, pipeline document mode answers+flags+abstains. **61 passed, 3 skipped.**
Verified live: upload a .txt, ask against it → grounded answer cited to the doc, flagged
non-authoritative; attach button renders; empty chip bug fixed; no console errors. Added deps:
`pypdf` (requirements.txt), `TRACECDS_DISABLE_UPLOAD` (.env.example).

**Next:** Increment 7 — Phase 7 "more features" triage, then Phase 8 eval.
