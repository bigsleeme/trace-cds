# TraceCDS — Current State (Step 0 map)

_Written for the TRACECDS_UPGRADE_PLAN.md Step 0. Snapshot as of 2026-12-10._
_This is the ground truth the upgrade phases must adapt to. Update it at the end of each phase._

## One-line summary

TraceCDS is a **FastAPI** app (`app.py`) that answers drug questions from **FDA labels first, then web**, using a **single hosted LLM** (DeepInfra Nemotron) with **grounded synthesis + in-code guardrails + an LLM entailment check**. Retrieval is **BM25 over a local JSONL corpus** (dense embeddings exist but are disabled in production for RAM). It runs **live on this Mac via launchd + a Cloudflare tunnel**, not via the repo's Docker compose.

## Stack (as actually deployed)

| Layer | Reality | Notes |
| --- | --- | --- |
| Backend | FastAPI + uvicorn (`app.py`, port 7860) | Endpoints: `/`, `/api/config`, `/api/ask` (keyless, same-origin), `/v1/ask` `/v1/info` `/v1/health` `/v1/interactions` (bearer auth) |
| Frontend | Custom static HTML/CSS/JS in `chat/` | NOT Gradio (the docker-compose comment is stale). Now has localStorage chat history. |
| Retrieval | `BM25Retriever` over `data/corpus.jsonl` | `HybridRerankRetriever` (dense) available via `.[dense]` extra but **disabled in prod** (`TRACECDS_DISABLE_DENSE=1`, 8 GB RAM) |
| Generation | `LLMGenerator` (OpenAI-compatible → DeepInfra) | Model `nvidia/NVIDIA-Nemotron-3.5-Super-VL`. `ExtractiveGenerator` = quote-only fallback. **Single model, not an ensemble.** |
| Verification | `guardrails.check_statement` + `LLMGenerator.supports()` entailment | Every statement must cite a passage, numbers must appear in source, no directive language (FDA non-device CDS C1–C4) |
| Verdict | `verdict.py` — code-computed `Verdict` (summary, confidence 0–100, claims, unverified) | Built from already-verified statements; no extra LLM call. Deterministic score from source tier + corroboration. Shipped 2026-12-10. |
| Exports | `export.py` — Markdown/JSON/CSV/BibTeX/RIS (stdlib) + DOCX/XLSX (optional, pure-Python) | `POST /api/export`; UI copy-with-citations + Export menu. PDF deferred (WeasyPrint system deps). Shipped 2026-12-11. |
| Diagrams | `diagram.py` — Mermaid provenance flowchart from supported claims (`verdict.diagram_mermaid`) | Client lazy-loads mermaid@11 from CDN. Chemical/3D/network diagrams deferred (need PubChem/PDB connectors). Shipped 2026-12-11. |
| Doc upload | `documents.py` — PDF(pypdf)/DOCX/TXT → per-request BM25; `pipeline` mode `document` | `POST /api/upload` (ephemeral in-memory, TTL 2h). Tagged tier 5 (not authoritative). OCR/fact-check/translate deferred. Shipped 2026-12-11. |
| Sources | openFDA/DailyMed labels (`sources.py`) + **PubMed/ClinicalTrials.gov/RxNorm** (`clinical.py`, tier 2–3) + SearXNG web (`web.py`) | Clinical connectors added 2026-12-10 (keyless, live, best-effort). **EMA deferred** (no free JSON API). |
| Trust | `trust.py` — **5 tiers** (1 Regulatory … 5 Unverified) via `config/source_tiers.yaml` | Assigned by code from domain; legacy approved/reputable/unverified string derived from the tier. `Passage.tier` + UI tier badges shipped 2026-12-10. |
| Web search | Self-hosted **SearXNG** (`com.tracecds.searxng`, :8888) | `web_available` checked once at import — must be up before app starts |
| Deployment | **launchd services on this Mac** + **Cloudflare tunnel** | `com.tracecds.chat` → `tracecds-services/run-chat.sh`. NOT the repo's docker-compose. |
| Config | env via `tracecds-services/tracecds.env` (gitignored) | `.env.example` documents vars. Secrets never committed. |

## Key modules (`src/tracecds/`)

- `pipeline.py` — `TraceCDS.ask()` → `_ask_labels` / `_ask_web`; `_retrieve` (product-aware), `_diversify`, `_verified` (guardrails + entailment).
- `retrieval.py` — `BM25Retriever`, `HybridRerankRetriever`, `mentioned_drugs`, `mentioned_sources`.
- `generate.py` — `LLMGenerator` (synthesis prompt + `supports()` entailment), `ExtractiveGenerator`.
- `guardrails.py` — `check_statement` (citation + numbers-in-source + support/entailment + no-directive).
- `sources.py` — openFDA label fetch + section chunking (`SECTIONS` map).
- `web.py` — SearXNG search + HTML text extraction.
- `trust.py` — domain → {approved, reputable, unverified}.
- `schema.py` — `Passage`, `Citation`, `Answer`, `CriterionCheck` dataclasses.
- `chunking.py`, `tables.py`, `text.py`, `evaluate.py`, `cli.py`, `tables.py`.

## What already exists toward the plan

- **Phase 1 (containerise):** `Dockerfile` + `docker-compose.yml` exist — but the compose stack targets **local Ollama inference** (BioMistral-7B) + Caddy, which is the *self-hosting* story, **not** the live hosted-API deployment and **not** the "no local inference / 8 GB" path the plan wants. Divergent.
- **Phase 2 (tiers/sources):** `trust.py` (3-tier), `sources.py` (openFDA), `web.py` (SearXNG) exist. No vector store (Qdrant). `Passage` already carries `passage_id, text, drug, section, source_title, source_url, effective_date, trust, publisher` — close to the plan's chunk schema but missing `published_date` vs `effective_date` naming, `retrieved_date`, `page`, and tier is a string not 1–5.
- **Phase 8 (eval):** `eval/compliance_suite.jsonl` + `eval/results/` exist (compliance-focused). The plan wants an accuracy + planted-false-claim eval.
- `scanner/` — a separate subsystem (feed/scans/backtest/alerts); unclear relation to the drug app; possibly repurposable for Phase 7 "label change / shortage alerts" or vestigial. **Flag for triage.**

## Hard constraints (carried forward)

- **8 GB RAM dev machine** → hosted model APIs only; no local LLM inference for the main path. (Dense retrieval disabled for the same reason.)
- **Everything open source / free to run.** Keys in env, never hardcoded; new vars go in `.env.example`.
- **EB-2 truthfulness:** public claims (compliance %, accuracy) must be re-verified after any pipeline change before being cited.
- **Live service must not break.** It serves real traffic via Cloudflare; architecture changes need a safe migration path.

## Biggest gaps between plan and reality (detail in DECISIONS.md)

1. **No Qdrant** — retrieval is BM25/JSONL. Plan assumes a vector DB throughout.
2. **Single LLM, not an ensemble** — plan wants 3 answer models + 1 verdict model (≈4 calls/query) via OpenRouter/NVIDIA. Cost + latency + new keys.
3. **3-tier vs 5-tier trust** — needs a mapping migration touching `trust.py`, `schema.py`, guardrails, and UI.
4. **Deploy: Mac+launchd+Cloudflare vs Docker/cloud** — plan Phase 1 wants off-laptop containerised deploy; live already works on the Mac.
5. **Model IDs in the plan are placeholders** (`deepseek-v4.1`, `glm-5.3`, `kimi-k3.1-pro`, nemotron reasoning) — must be verified on each provider before use.
