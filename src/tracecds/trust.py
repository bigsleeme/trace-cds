"""Classify sources by how authoritative they are for healthcare information.

Tiers are assigned BY CODE from the source domain; models never set or change
them. The mapping lives in ``config/source_tiers.yaml`` (editable), with a
built-in fallback here so the service never depends on the file parsing.

Five tiers (1 most authoritative):

    1 Regulatory         FDA/EMA drug labeling & regulators. Can settle a claim alone.
    2 Clinical evidence  Trials, systematic reviews, guidelines, public-health authorities.
    3 Reference          NIH/NLM reference, RxNorm, clinical references, academic centers.
    4 Professional media Medical news and recognized professional/consumer drug sites.
    5 Unverified         Everything else (forums, social, blogs, wikis). DEFAULT.

Legacy string tiers (``approved`` / ``reputable`` / ``unverified``) are still
derived from the integer tier for backward compatibility with existing callers.
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlparse

# --------------------------------------------------------------------------- #
# Tier metadata (labels/badges shown in the UI)
# --------------------------------------------------------------------------- #

TIER_META: dict[int, dict[str, str]] = {
    1: {"label": "Regulatory", "short": "Regulatory",
        "description": "FDA/EMA drug labeling and regulatory agencies."},
    2: {"label": "Clinical evidence", "short": "Clinical evidence",
        "description": "Peer-reviewed trials and reviews, trial registries, clinical guidelines."},
    3: {"label": "Reference", "short": "Reference",
        "description": "NIH/NLM reference, RxNorm, recognized clinical references."},
    4: {"label": "Professional media", "short": "Prof. media",
        "description": "Medical news and recognized professional/consumer drug sites."},
    5: {"label": "Unverified", "short": "Unverified",
        "description": "Forums, social media, blogs, wikis, vendors, and other unverified sources."},
}

DEFAULT_TIER = 5

# Built-in fallback mapping (domain -> tier). Kept in sync with
# config/source_tiers.yaml; the YAML file, when present, overrides this.
_FALLBACK_DOMAINS: dict[int, set[str]] = {
    1: {"fda.gov", "accessdata.fda.gov", "dailymed.nlm.nih.gov", "ema.europa.eu"},
    2: {
        "pubmed.ncbi.nlm.nih.gov", "ncbi.nlm.nih.gov", "clinicaltrials.gov",
        "cochranelibrary.com", "nejm.org", "jamanetwork.com", "thelancet.com",
        "bmj.com", "annals.org", "ahajournals.org", "pediatrics.aappublications.org",
        "who.int", "cdc.gov", "nice.org.uk", "uspreventiveservicestaskforce.org",
        "ahrq.gov", "aafp.org", "idsociety.org", "acponline.org", "asco.org",
        "acog.org", "aap.org", "aad.org", "heart.org", "diabetes.org", "psychiatry.org",
    },
    3: {
        "medlineplus.gov", "nih.gov", "nlm.nih.gov", "rxnav.nlm.nih.gov", "cancer.gov",
        "cms.gov", "hhs.gov", "va.gov", "health.mil", "samhsa.gov", "healthdata.gov",
        "canada.ca", "healthychildren.org", "mayoclinic.org", "clevelandclinic.org",
        "hopkinsmedicine.org", "mskcc.org", "mdanderson.org", "stanfordhealthcare.org",
        "massgeneral.org", "uptodate.com", "merckmanuals.com", "nhs.uk", "kidshealth.org",
        "childrenshospital.org", "chop.edu",
    },
    4: {
        "drugs.com", "rxlist.com", "medscape.com", "webmd.com", "healthline.com",
        "goodrx.com", "verywellhealth.com", "medicalnewstoday.com", "pharmacytimes.com",
        "ashp.org", "statnews.com",
    },
    5: {"reddit.com", "quora.com", "wikipedia.org", "facebook.com", "x.com",
        "twitter.com", "youtube.com"},
}


def _load_domain_tiers() -> dict[str, int]:
    """Build a flat {domain: tier} map from the YAML config, falling back to the
    built-in mapping if the file or PyYAML is unavailable."""
    mapping: dict[str, int] = {}
    # start from the built-in fallback so anything in code is always covered
    for tier, domains in _FALLBACK_DOMAINS.items():
        for d in domains:
            mapping[d] = tier
    # overlay the editable YAML config when we can read it
    cfg = Path(__file__).resolve().parents[2] / "config" / "source_tiers.yaml"
    try:
        import yaml  # type: ignore

        if cfg.is_file():
            data = yaml.safe_load(cfg.read_text(encoding="utf-8")) or {}
            for tier, spec in (data.get("tiers") or {}).items():
                t = int(tier)
                for d in (spec or {}).get("domains", []) or []:
                    mapping[str(d).lower()] = t
    except Exception:
        pass  # keep the built-in fallback
    return mapping


_DOMAIN_TIERS: dict[str, int] = _load_domain_tiers()

# --------------------------------------------------------------------------- #
# Legacy 3-level labels (derived from the integer tier)
# --------------------------------------------------------------------------- #

# tiers 1-3 can support/settle a claim -> "approved"; tier 4 context -> "reputable";
# tier 5 -> "unverified". Keeps old callers and CSS working during the migration.
_TIER_TO_LEGACY = {1: "approved", 2: "approved", 3: "approved", 4: "reputable", 5: "unverified"}

LABELS = {
    "approved": "Approved healthcare source",
    "reputable": "Recognized source (not regulatory or peer-reviewed)",
    "unverified": "Not an approved healthcare source",
}

RANK = {"approved": 0, "reputable": 1, "unverified": 2}


def domain_of(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def _tier_for_host(host: str) -> int:
    # exact or subdomain match; prefer the most authoritative (lowest) tier found
    best = DEFAULT_TIER
    for domain, tier in _DOMAIN_TIERS.items():
        if host == domain or host.endswith("." + domain):
            best = min(best, tier)
    if best == DEFAULT_TIER and host.endswith(".edu"):
        best = 3  # academic institutions default to Reference
    return best


def tier_of(url: str) -> int:
    """Return the integer trust tier (1-5) for a URL; unknown domains -> 5."""
    return _tier_for_host(domain_of(url))


def tier_meta(tier: int) -> dict[str, str]:
    return TIER_META.get(int(tier), TIER_META[DEFAULT_TIER])


def legacy_label(tier: int) -> str:
    """Map an integer tier to the legacy approved/reputable/unverified string."""
    return _TIER_TO_LEGACY.get(int(tier), "unverified")


def classify(url: str) -> str:
    """Legacy 3-level classification, derived from the integer tier."""
    return legacy_label(tier_of(url))
