"""Live clinical-evidence connectors: PubMed, ClinicalTrials.gov, RxNorm.

All three are free, keyless U.S. National Library of Medicine / NIH services.
Each passage returned is tagged BY CODE with its trust tier and carries a link
back to the source so a clinician can check it:

    PubMed             tier 2  Clinical evidence  (peer-reviewed literature)
    ClinicalTrials.gov tier 2  Clinical evidence  (trial registry/results)
    RxNorm (RxNav)     tier 3  Reference          (drug identity/normalization)

Design notes:
- Network I/O goes through ``_fetch_text`` / ``_fetch_json`` so tests can stub it.
- Availability is best-effort: nothing is pinged at import, and any connector
  failure yields no passages rather than raising. This deliberately avoids the
  "capability disabled once at startup" problem that bit web search before.
- A trial being *registered* is not evidence of efficacy; callers should flag
  ClinicalTrials.gov content accordingly (the pipeline adds a limitation note).
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date as _date

from .chunking import chunk_text
from .schema import Passage

USER_AGENT = "TraceCDS/0.2 (+https://github.com/bigsleeme/trace-cds; research)"

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
CT_API = "https://clinicaltrials.gov/api/v2/studies"
RXNAV = "https://rxnav.nlm.nih.gov/REST"


class ClinicalEvidence:
    """Aggregates free clinical-evidence sources into tiered passages."""

    def __init__(self, timeout: int = 20, max_pubmed: int = 4, max_trials: int = 4,
                 ncbi_api_key: str | None = None) -> None:
        self.timeout = timeout
        self.max_pubmed = max_pubmed
        self.max_trials = max_trials
        self.ncbi_api_key = ncbi_api_key

    # ----------------------------------------------------------------- transport
    def _fetch_text(self, url: str) -> str:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            charset = resp.headers.get_content_charset() or "utf-8"
            return resp.read(3_000_000).decode(charset, errors="replace")

    def _fetch_json(self, url: str) -> dict:
        return json.loads(self._fetch_text(url))

    # ----------------------------------------------------------------- PubMed
    def pubmed(self, query: str) -> list[Passage]:
        """Top peer-reviewed articles for a query, as tier-2 passages with abstracts."""
        params = {"db": "pubmed", "retmode": "json", "retmax": str(self.max_pubmed),
                  "sort": "relevance", "term": query}
        if self.ncbi_api_key:
            params["api_key"] = self.ncbi_api_key
        search_url = f"{EUTILS}/esearch.fcgi?{urllib.parse.urlencode(params)}"
        ids = (self._fetch_json(search_url).get("esearchresult", {}) or {}).get("idlist", []) or []
        if not ids:
            return []
        fetch_params = {"db": "pubmed", "retmode": "xml", "id": ",".join(ids)}
        if self.ncbi_api_key:
            fetch_params["api_key"] = self.ncbi_api_key
        xml = self._fetch_text(f"{EUTILS}/efetch.fcgi?{urllib.parse.urlencode(fetch_params)}")
        return self._parse_pubmed_xml(xml)

    @staticmethod
    def _parse_pubmed_xml(xml: str) -> list[Passage]:
        passages: list[Passage] = []
        try:
            root = ET.fromstring(xml)
        except ET.ParseError:
            return []
        retrieved = _date.today().isoformat()
        for art in root.findall(".//PubmedArticle"):
            pmid = (art.findtext(".//PMID") or "").strip()
            title = " ".join((art.findtext(".//Article/ArticleTitle") or "").split())
            abstract = " ".join(
                " ".join((seg.text or "").split())
                for seg in art.findall(".//Abstract/AbstractText")
            ).strip()
            journal = (art.findtext(".//Journal/Title") or "").strip()
            year = (art.findtext(".//JournalIssue/PubDate/Year")
                    or art.findtext(".//JournalIssue/PubDate/MedlineDate") or "").strip()
            if not pmid or not title:
                continue
            url = f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
            header = f"{title} ({journal}, {year})." if journal or year else f"{title}."
            body = f"{header} {abstract}".strip()
            for j, chunk in enumerate(chunk_text(body, max_chars=700)[:6]):
                passages.append(Passage(
                    passage_id=f"pubmed:{pmid}:{j}", text=chunk, drug="",
                    section=title[:120], source_title=f"PubMed: {title}"[:200],
                    source_url=url, effective_date=year, tier=2,
                    publisher="pubmed.ncbi.nlm.nih.gov", retrieved_date=retrieved,
                    page=f"PMID {pmid}"))
        return passages

    # ----------------------------------------------------------------- ClinicalTrials.gov
    def trials(self, query: str) -> list[Passage]:
        """Registered studies matching a query, as tier-2 passages."""
        params = {"query.term": query, "pageSize": str(self.max_trials), "format": "json"}
        data = self._fetch_json(f"{CT_API}?{urllib.parse.urlencode(params)}")
        studies = data.get("studies", []) or []
        retrieved = _date.today().isoformat()
        passages: list[Passage] = []
        for st in studies:
            ps = st.get("protocolSection", {}) or {}
            ident = ps.get("identificationModule", {}) or {}
            nct = (ident.get("nctId") or "").strip()
            title = (ident.get("briefTitle") or "").strip()
            if not nct or not title:
                continue
            status = (ps.get("statusModule", {}) or {}).get("overallStatus", "")
            conditions = (ps.get("conditionsModule", {}) or {}).get("conditions", []) or []
            interventions = [i.get("name", "") for i in
                             (ps.get("armsInterventionsModule", {}) or {}).get("interventions", []) or []]
            summary = (ps.get("descriptionModule", {}) or {}).get("briefSummary", "")
            url = f"https://clinicaltrials.gov/study/{nct}"
            head = (f"{title} — status: {status or 'unknown'}; "
                    f"conditions: {', '.join(conditions) or 'n/a'}; "
                    f"interventions: {', '.join(i for i in interventions if i) or 'n/a'}.")
            body = f"{head} {summary}".strip()
            for j, chunk in enumerate(chunk_text(body, max_chars=700)[:4]):
                passages.append(Passage(
                    passage_id=f"nct:{nct}:{j}", text=chunk, drug="",
                    section=f"Trial {nct}", source_title=f"ClinicalTrials.gov: {title}"[:200],
                    source_url=url, effective_date="", tier=2,
                    publisher="clinicaltrials.gov", retrieved_date=retrieved, page=nct))
        return passages

    # ----------------------------------------------------------------- RxNorm
    def rxnorm(self, drug: str) -> list[Passage]:
        """One normalization passage for a drug name: ingredient, brands, dose forms."""
        drug = (drug or "").strip()
        if not drug:
            return []
        rx = self._fetch_json(f"{RXNAV}/rxcui.json?name={urllib.parse.quote(drug)}")
        ids = ((rx.get("idGroup", {}) or {}).get("rxnormId", []) or [])
        if not ids:
            return []
        rxcui = ids[0]
        related = self._fetch_json(f"{RXNAV}/rxcui/{rxcui}/related.json?tty=IN+BN+SCDF")
        groups = ((related.get("relatedGroup", {}) or {}).get("conceptGroup", []) or [])
        by_tty: dict[str, list[str]] = {}
        for g in groups:
            tty = g.get("tty", "")
            names = [c.get("name", "") for c in (g.get("conceptProperties", []) or [])]
            if names:
                by_tty[tty] = sorted({n for n in names if n})
        ingredients = by_tty.get("IN", [])
        brands = by_tty.get("BN", [])[:12]
        forms = by_tty.get("SCDF", [])[:8]
        parts = [f"RxNorm normalizes '{drug}' to RxCUI {rxcui}."]
        if ingredients:
            parts.append(f"Active ingredient(s): {', '.join(ingredients)}.")
        if brands:
            parts.append(f"Brand names include: {', '.join(brands)}.")
        if forms:
            parts.append(f"Dose forms include: {', '.join(forms)}.")
        text = " ".join(parts)
        url = f"https://mor.nlm.nih.gov/RxNav/search?searchBy=RXCUI&searchTerm={rxcui}"
        return [Passage(
            passage_id=f"rxnorm:{rxcui}", text=text, drug="", section="RxNorm normalization",
            source_title=f"RxNorm: {drug}", source_url=url, effective_date="", tier=3,
            publisher="rxnav.nlm.nih.gov", retrieved_date=_date.today().isoformat(),
            page=f"RxCUI {rxcui}")]

    # ----------------------------------------------------------------- aggregate
    def passages_for(self, question: str, drugs: list[str] | None = None) -> list[Passage]:
        """Gather tiered clinical-evidence passages for a question. Each source is
        best-effort: one failing does not stop the others."""
        out: list[Passage] = []
        for fn in (lambda: self.pubmed(question),
                   lambda: self.trials(drugs[0] if drugs else question)):
            try:
                out.extend(fn())
            except Exception:  # noqa: BLE001 -- best-effort connector
                pass
        for drug in (drugs or [])[:2]:
            try:
                out.extend(self.rxnorm(drug))
            except Exception:  # noqa: BLE001
                pass
        return out
