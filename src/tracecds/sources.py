"""Fetch FDA drug labels (Structured Product Labeling) from openFDA.

openFDA drug labels are U.S. government data and may be redistributed.
Each passage keeps a link back to the label on DailyMed so a clinician can
check the original wording.
"""

from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from datetime import date as _date
from typing import Any, Iterable

from .chunking import chunk_text
from .schema import Passage
from .tables import html_table_to_markdown

OPENFDA_LABEL_URL = "https://api.fda.gov/drug/label.json"
DAILYMED_URL = "https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid={set_id}"

# Label sections indexed, with human-readable names.
SECTIONS: dict[str, str] = {
    "boxed_warning": "Boxed Warning",
    "indications_and_usage": "Indications and Usage",
    "dosage_and_administration": "Dosage and Administration",
    "dosage_forms_and_strengths": "Dosage Forms and Strengths",
    "contraindications": "Contraindications",
    "warnings_and_cautions": "Warnings and Precautions",
    "warnings": "Warnings",
    "precautions": "Precautions",
    "adverse_reactions": "Adverse Reactions",
    "drug_interactions": "Drug Interactions",
    "use_in_specific_populations": "Use in Specific Populations",
    "pregnancy": "Pregnancy",
    "pediatric_use": "Pediatric Use",
    "geriatric_use": "Geriatric Use",
    "overdosage": "Overdosage",
    "mechanism_of_action": "Mechanism of Action",
}


def fetch_label(generic_name: str, api_key: str | None = None, timeout: int = 30) -> dict[str, Any]:
    """Return the most recent openFDA label record for a generic drug name."""
    query = f'openfda.generic_name:"{generic_name}"'
    params = {"search": query, "limit": "1", "sort": "effective_time:desc"}
    if api_key:
        params["api_key"] = api_key
    url = f"{OPENFDA_LABEL_URL}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": "TraceCDS/0.1 (research)"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    results = payload.get("results") or []
    if not results:
        raise LookupError(f"No openFDA label found for '{generic_name}'")
    return results[0]


def _single_ingredient_score(generic_name: str, term: str) -> int:
    """Rank a candidate label for `term`: prefer the single-ingredient product
    that is exactly this drug over combination products that merely contain it."""
    g = generic_name.lower().strip()
    combo = any(sep in g for sep in (" and ", ",", ";", "/"))
    if g == term:
        return 0            # exact single-ingredient match -- best
    if not combo and term in g:
        return 1            # single ingredient, name contains the term
    if not combo:
        return 2
    return 3                # combination product -- last resort


def search_label(term: str, api_key: str | None = None, timeout: int = 15) -> tuple[dict[str, Any], str] | None:
    """Look a drug up live on openFDA by generic OR brand name.

    Returns (label record, matched generic name) or None if nothing matched.
    Prefers the single-ingredient product that IS the drug over combination
    products that merely contain it. Used for on-demand lookup of drugs not
    already in the local corpus.
    """
    term = term.strip().lower()
    if not term:
        return None
    for field in ("openfda.generic_name", "openfda.brand_name"):
        params = {"search": f'{field}:"{term}"', "limit": "10", "sort": "effective_time:desc"}
        if api_key:
            params["api_key"] = api_key
        url = f"{OPENFDA_LABEL_URL}?{urllib.parse.urlencode(params)}"
        req = urllib.request.Request(url, headers={"User-Agent": "TraceCDS/0.2 (research)"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except Exception:  # noqa: BLE001  (404/no-match/transient -> try next field)
            continue
        results = payload.get("results") or []
        if not results:
            continue
        best = min(results, key=lambda r: _single_ingredient_score(
            (r.get("openfda", {}).get("generic_name") or [term])[0], term))
        name = (best.get("openfda", {}).get("generic_name") or [term])[0].lower()
        return best, name
    return None


def _format_date(raw: str) -> str:
    return f"{raw[:4]}-{raw[4:6]}-{raw[6:8]}" if re.fullmatch(r"\d{8}", raw or "") else raw or ""


def label_to_passages(label: dict[str, Any], drug: str | None = None) -> list[Passage]:
    """Split one label record into section-tagged passages, tables kept whole."""
    openfda = label.get("openfda", {})
    name = drug or (openfda.get("generic_name") or ["unknown"])[0].lower()
    brand = (openfda.get("brand_name") or [""])[0]
    set_id = label.get("set_id", "")
    url = DAILYMED_URL.format(set_id=set_id) if set_id else ""
    title = f"FDA label: {name}" + (f" ({brand})" if brand else "")
    date = _format_date(label.get("effective_time", ""))
    retrieved = _date.today().isoformat()

    passages: list[Passage] = []
    for key, section in SECTIONS.items():
        for i, block in enumerate(label.get(key, []) or []):
            for j, chunk in enumerate(chunk_text(block)):
                passages.append(Passage(
                    passage_id=f"{name}:{key}:{i}:{j}", text=chunk, drug=name,
                    section=section, source_title=title, source_url=url,
                    effective_date=date, tier=1, publisher="FDA label (DailyMed)",
                    retrieved_date=retrieved))
        for i, html in enumerate(label.get(f"{key}_table", []) or []):
            md = html_table_to_markdown(html)
            if md:
                passages.append(Passage(
                    passage_id=f"{name}:{key}_table:{i}", text=md, drug=name,
                    section=f"{section} (table)", source_title=title,
                    source_url=url, effective_date=date, is_table=True, tier=1,
                    publisher="FDA label (DailyMed)", retrieved_date=retrieved))
    return passages


def build_corpus(drugs: Iterable[str], api_key: str | None = None,
                 delay: float = 0.0, verbose: bool = False) -> list[Passage]:
    """Fetch labels for several drugs and return all passages.

    Drugs with no openFDA label (or a transient fetch error) are skipped rather
    than aborting the whole batch, so a large list ingests cleanly. `delay`
    throttles requests to stay under openFDA's rate limit.
    """
    import sys
    import time

    corpus: list[Passage] = []
    skipped: list[str] = []
    for i, drug in enumerate(drugs):
        try:
            label = fetch_label(drug, api_key=api_key)
            corpus.extend(label_to_passages(label, drug=drug.lower()))
            if verbose:
                print(f"  [{i + 1}] {drug}: ok", file=sys.stderr)
        except Exception as exc:  # noqa: BLE001  (skip unmatched names / transient errors)
            skipped.append(drug)
            if verbose:
                print(f"  [{i + 1}] {drug}: skipped ({exc})", file=sys.stderr)
        if delay:
            time.sleep(delay)
    if skipped and verbose:
        print(f"Skipped {len(skipped)}: {', '.join(skipped)}", file=sys.stderr)
    return corpus


def save_corpus(passages: list[Passage], path: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        for p in passages:
            f.write(json.dumps(p.to_dict(), ensure_ascii=False) + "\n")


def load_corpus(path: str) -> list[Passage]:
    with open(path, encoding="utf-8") as f:
        return [Passage.from_dict(json.loads(line)) for line in f if line.strip()]
