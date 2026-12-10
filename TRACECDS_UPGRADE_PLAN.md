# TraceCDS Upgrade Plan — Implementation Spec for Claude Code

> Drop this file in the root of the TraceCDS repo and tell Claude Code:
> "Read TRACECDS_UPGRADE_PLAN.md and implement it phase by phase. Start with Step 0."

## Goal

TraceCDS answers drug and medical questions for healthcare practitioners with:

1. A final **verdict** built only from claims a trusted source supports.
2. A **link** for every source.
3. A **trust tier** for every source (FDA label down to forum post).
4. Clear flags where sources or models **disagree**, and where online claims are **unverified**.

Accuracy and traceability matter more than speed. Extra API calls and slower responses are acceptable.

## Rules for Claude Code

- **Step 0 first:** read the existing codebase before changing anything. Map the current stack (backend framework, frontend, vector store, LLM calls, deployment). Write a short `docs/CURRENT_STATE.md` and adapt every step below to what already exists. Reuse existing modules instead of duplicating them.
- Everything must stay **open source and free to run**. Use hosted model APIs (no local model inference: the dev machine has 8 GB RAM).
- Keep model names, API base URLs and keys in config / environment variables. Never hardcode keys. Add new variables to `.env.example`.
- Work one phase at a time. At the end of each phase: run the app, run tests, commit with a clear message, and update `docs/CURRENT_STATE.md`.
- If a provider, model or free tier in this spec is unavailable, pick the closest open-weight alternative, note it in `docs/DECISIONS.md`, and continue.
- Do not log or store user-uploaded documents beyond the session unless the user saves them.

---

## Architecture

```
Question
  -> Retrieve evidence (Qdrant + openFDA, DailyMed, PubMed, ClinicalTrials.gov, web search)
     each passage tagged by code with tier 1-5, URL, date, passage ID
  -> 3 answer models in parallel, same passages
     each returns claims tagged with passage IDs
  -> Verdict model (gets question + passages + 3 answers)
     keeps only claims supported by tier 1-3 passages, flags conflicts and unverified claims
  -> Citation check (code): every ID exists, every URL resolves
     on failure: send back to verdict model once for repair, then show a warning
  -> Answer page: verdict, tier badges, linked sources, conflicts, unverified claims, diagram
```

## Configuration

```env
# Answer models (OpenAI-compatible endpoints where possible)
ANSWER_MODEL_A=nvidia/nemotron-<current reasoning model>
ANSWER_MODEL_A_BASE_URL=https://integrate.api.nvidia.com/v1
ANSWER_MODEL_B=deepseek/deepseek-v4.1
ANSWER_MODEL_C=z-ai/glm-5.3
ANSWER_MODELS_BASE_URL=https://openrouter.ai/api/v1
VERDICT_MODEL=moonshotai/kimi-k3.1-pro
VERDICT_MODEL_BASE_URL=https://openrouter.ai/api/v1

NVIDIA_API_KEY=
OPENROUTER_API_KEY=

QDRANT_URL=
QDRANT_API_KEY=
EMBEDDING_MODEL=<small open embedding model or free embedding API>

ENSEMBLE_TIMEOUT_SECONDS=120
MIN_ANSWER_MODELS=2   # proceed if at least this many answer models return
```

Confirm exact model IDs on each provider before use. The pipeline must work with any 2–3 answer models.

---

## Phase 1 — Move off the laptop

- Containerise the app (`Dockerfile`, `docker-compose.yml` with app + Qdrant).
- Replace any local model inference with hosted API calls behind one `llm_client` module (OpenAI-compatible client, retries, timeouts).
- Add deployment notes for a small cloud instance (e.g. Oracle Cloud Always Free ARM) in `docs/DEPLOY.md`.

**Done when:** the app runs via `docker compose up` with no local LLM, and memory use stays well under 2 GB.

## Phase 2 — Sources and trust tiers

Tiers are assigned **by code**, from domain and source type. Models never assign or change tiers.

| Tier | Badge | Sources | Verdict use |
| --- | --- | --- | --- |
| 1 | Regulatory | FDA labels (DailyMed, openFDA), EMA product information | Can settle a claim alone |
| 2 | Clinical evidence | PubMed RCTs and systematic reviews, ClinicalTrials.gov results, clinical guidelines | Settles a claim; show study date |
| 3 | Reference | NIH/NLM (MedlinePlus, LiverTox), RxNorm, peer-reviewed reviews | Supports; cannot override tier 1–2 |
| 4 | Professional media | Medical news, professional society blogs | Context only |
| 5 | Unverified | Forums, social media, personal blogs, AI-generated pages | Shown as "what people are saying"; never the basis of a verdict |

Tasks:

- `sources/` module with one connector per source: openFDA, DailyMed, RxNorm, PubMed E-utilities, ClinicalTrials.gov, web search (tier 5 by default).
- `tiers.py`: domain/type → tier mapping in a config file (`config/source_tiers.yaml`), unknown domains default to tier 5.
- Every stored chunk carries: `passage_id`, `text`, `tier`, `source_name`, `title`, `url`, `published_date`, `retrieved_date`, `page` (if any).
- Ingestion script for labels of common drugs, with re-ingest on a schedule.
- UI: tier badge on every citation; hovering shows the exact supporting sentence.

**Done when:** a query returns passages from at least openFDA/DailyMed and PubMed, each with tier, URL and dates.

## Phase 3 — Ensemble and verdict

- `ensemble/answer.py`: call answer models in parallel (async). Each gets the question and the same passages, and must return:

```json
{
  "model": "...",
  "claims": [{"text": "...", "passage_ids": ["P3", "P7"]}],
  "answer": "..."
}
```

- `ensemble/verdict.py`: verdict model receives question, passages (with tiers) and all answers. System prompt must instruct it to:
  1. Split answers into individual claims.
  2. Keep a claim only if a tier 1–3 passage supports it.
  3. Mark conflicts between sources, showing both sides.
  4. List tier 5 claims separately as unverified, noting any higher-tier passage that contradicts them.
  5. Rate confidence from source tier and model agreement.
  6. Never introduce a claim not found in the passages.

- Verdict output schema (validate with Pydantic or equivalent):

```json
{
  "verdict": "Short answer in plain language",
  "confidence": "high | moderate | low",
  "claims": [
    {"text": "...", "sources": ["P3", "P7"], "models_agreeing": 3, "status": "supported"}
  ],
  "conflicts": [{"topic": "...", "side_a": ["P2"], "side_b": ["P9"]}],
  "unverified_claims": [{"text": "...", "source": "P12", "contradicted_by": ["P3"]}],
  "sources": [{"id": "P3", "tier": 1, "title": "...", "url": "...", "date": "..."}],
  "diagram_mermaid": "optional Mermaid code built only from supported claims"
}
```

- `ensemble/citation_check.py`: verify every cited ID exists in retrieved passages and every URL returns 2xx/3xx. On failure, one repair round with the verdict model; if still failing, show the answer with a visible warning.
- If fewer than `MIN_ANSWER_MODELS` respond, return an error state rather than a weak verdict.
- UI: verdict, confidence, claims with "N of 3 models agree", conflicts panel, unverified panel, sources list.
- Always show a disclaimer: research tool for practitioners, not medical advice.

**Done when:** a question returns a valid verdict JSON rendered in the UI, and a planted false forum claim appears only under unverified claims.

## Phase 4 — Diagrams (open source)

| Tool | Use | Licence |
| --- | --- | --- |
| Mermaid | Mechanism-of-action flowcharts, dosing timelines | MIT |
| Cytoscape.js | Interactive drug–drug interaction network, edges coloured by severity | MIT |
| RDKit | 2D chemical structure images from PubChem SMILES | BSD |
| Graphviz | Metabolic pathway diagrams, server-side | EPL |
| Apache ECharts | Adverse-event counts (openFDA) and trial result charts | Apache 2.0 |

| 3Dmol.js | Interactive 3D drug molecule viewer (rotate, zoom) in the browser | BSD |
| Mol* (Molstar) | 3D drug bound to its target protein, from Protein Data Bank structures | MIT |

### 3D viewer

- Drug molecule: fetch the 3D conformer from PubChem (PUG REST, SDF format) by drug name or CID; render with 3Dmol.js (ball-and-stick and surface views).
- Drug–target view: look up target protein structures in the RCSB Protein Data Bank (prefer entries with the drug as a bound ligand); render with Mol*, highlighting the ligand and binding site.
- Show the data source (PubChem CID or PDB ID with link) under each viewer. If no structure exists, say so instead of showing anything.
- Load viewers lazily so pages without 3D stay fast. Add PNG snapshot export of the current 3D view.

- Diagrams are built only from supported claims. Each node links to its source.
- Adverse-event charts are labelled "reported events, not proof of cause".

## Phase 5 — Document exports

Export menu on every answer. Every export includes the verdict, tier badges, full source links and a generated-on date.

| Format | Contents | Library |
| --- | --- | --- |
| PDF | Formatted answer, diagrams, sources page | WeasyPrint |
| Word (.docx) | Editable answer and sources | python-docx or Pandoc |
| Excel (.xlsx) | Sheets: Claims, Sources (with tiers), Interactions | openpyxl |
| PNG / SVG | Individual diagrams | Mermaid CLI, Cytoscape export, RDKit |
| CSV / JSON | Raw verdict data | standard library |
| BibTeX / RIS | Citations for Zotero etc. | standard library |

## Phase 6 — Document upload

1. **Extract:** Docling or PyMuPDF for PDF/DOCX; Tesseract OCR for scans and images.
2. **Chunk and embed** into a per-session Qdrant collection, tagged `user_document` (no trust tier), with page numbers.
3. **Ask:** ensemble answers from the document plus tiered sources, citing page numbers.
4. **Fact-check mode:** extract each drug claim in the document; mark it supported / contradicted / unverified with the deciding source.
5. **Translate:** translate the document or its summary into the user's language, keeping drug names and doses unchanged.

- Files are private to the user and deleted after the session unless saved.
- Show a warning not to upload documents containing patient identifiers.
- Enforce file size and type limits.

## Phase 7 — More features

- Drug comparison table: 2–3 drugs side by side (indication, dosing, interactions, warnings), every cell sourced.
- Label change alerts: flag recent FDA label or boxed-warning changes with dates.
- Saved research sessions with export.
- "Flag this claim" feedback button feeding a review queue.
- **Patient-friendly mode:** a toggle that rewrites the verified verdict in plain language for practitioners to give to patients. Uses only supported claims; keeps drug names, doses and warnings exact; keeps source links.
- **Special populations:** quick safety checks for pregnancy, breastfeeding, children and kidney impairment (add liver impairment and older adults if sources allow). Pull from the matching FDA label sections (e.g. "Use in Specific Populations"); each check shows its source and tier, or "no data in label".
- **Drug shortage alerts:** check the FDA drug shortage data for the queried drug; if in shortage, show status and date, and suggest alternatives only from tier 1–3 sources, clearly labelled for practitioner judgement.
- **Confidence score:** a visible score per answer and per claim, computed in code from (a) the highest source tier supporting it, (b) how many answer models agree, (c) whether conflicts exist. Show the breakdown on hover so users see why the score is what it is. Document the formula in `docs/DECISIONS.md`.

## Phase 8 — Evaluation

- `eval/questions.jsonl`: 50–100 questions with known answers from FDA labels, plus some with planted false claims.
- `eval/run_eval.py`: scores verdict accuracy, citation validity, and whether false claims are kept out of the verdict.
- Publish the questions and scores in the repo so anyone can check accuracy.

**Done when:** eval runs in one command and results are written to `eval/results.md`.

---

## Risks to handle in code

| Risk | Handling |
| --- | --- |
| Free API tiers change or rate-limit | Models in config; retries with backoff; fall back to 2 answer models |
| Models agree on a wrong answer | Verdict keeps a claim only with a tier 1–3 source |
| Verdict cites a passage that doesn't support it | Citation check plus visible supporting sentence |
| Treated as medical advice | Persistent disclaimer |
| Stale data | Show retrieval dates; scheduled re-ingest |
