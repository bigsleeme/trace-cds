from tracecds.clinical import ClinicalEvidence
from tracecds.pipeline import TraceCDS

PUBMED_XML = """<?xml version="1.0"?>
<PubmedArticleSet>
  <PubmedArticle><MedlineCitation>
    <PMID>111</PMID>
    <Article>
      <ArticleTitle>Statins in adults over 75: a randomized trial</ArticleTitle>
      <Abstract><AbstractText>Statins reduced cardiovascular events in adults over 75.</AbstractText></Abstract>
      <Journal><Title>NEJM</Title>
        <JournalIssue><PubDate><Year>2024</Year></PubDate></JournalIssue>
      </Journal>
    </Article>
  </MedlineCitation></PubmedArticle>
</PubmedArticleSet>"""

CT_JSON = {"studies": [{"protocolSection": {
    "identificationModule": {"nctId": "NCT01", "briefTitle": "Trial of exampledrug in hypertension"},
    "statusModule": {"overallStatus": "COMPLETED"},
    "conditionsModule": {"conditions": ["Hypertension"]},
    "armsInterventionsModule": {"interventions": [{"name": "exampledrug"}]},
    "descriptionModule": {"briefSummary": "A randomized study of exampledrug in adults with hypertension."},
}}]}

RX_RELATED = {"relatedGroup": {"conceptGroup": [
    {"tty": "IN", "conceptProperties": [{"name": "metformin"}]},
    {"tty": "BN", "conceptProperties": [{"name": "Glucophage"}]},
    {"tty": "SCDF", "conceptProperties": [{"name": "metformin Oral Tablet"}]},
]}}


class StubClinical(ClinicalEvidence):
    def _fetch_text(self, url):
        if "efetch" in url:
            return PUBMED_XML
        raise AssertionError(f"unexpected text fetch: {url}")

    def _fetch_json(self, url):
        if "esearch" in url:
            return {"esearchresult": {"idlist": ["111"]}}
        if "clinicaltrials.gov" in url:
            return CT_JSON
        if "rxcui.json" in url:
            return {"idGroup": {"rxnormId": ["860975"]}}
        if "related.json" in url:
            return RX_RELATED
        raise AssertionError(f"unexpected json fetch: {url}")


def test_pubmed_passages_are_tier2_with_links():
    ps = StubClinical().pubmed("statins in adults over 75")
    assert ps and all(p.tier == 2 for p in ps)
    assert all(p.source_url.startswith("https://pubmed.ncbi.nlm.nih.gov/111/") for p in ps)
    assert any("Statins reduced cardiovascular events" in p.text for p in ps)
    assert all(p.publisher == "pubmed.ncbi.nlm.nih.gov" for p in ps)


def test_trials_passages_are_tier2():
    ps = StubClinical().trials("exampledrug")
    assert ps and all(p.tier == 2 for p in ps)
    assert all("clinicaltrials.gov/study/NCT01" in p.source_url for p in ps)
    assert any("hypertension" in p.text.lower() for p in ps)


def test_rxnorm_passage_is_tier3():
    ps = StubClinical().rxnorm("metformin")
    assert len(ps) == 1 and ps[0].tier == 3
    assert "Glucophage" in ps[0].text and "860975" in ps[0].text
    assert ps[0].publisher == "rxnav.nlm.nih.gov"


def test_passages_for_is_resilient_to_a_failing_connector():
    class HalfBroken(StubClinical):
        def pubmed(self, query):
            raise RuntimeError("pubmed down")

    out = HalfBroken().passages_for("exampledrug in hypertension", drugs=["exampledrug"])
    # pubmed raised, but trials + rxnorm still produced passages
    assert out and any(p.publisher == "clinicaltrials.gov" for p in out)


def test_pipeline_clinical_mode_answers_and_is_not_flagged(passages):
    system = TraceCDS(passages, clinical=StubClinical())
    ans = system.ask("statins in adults over 75", mode="clinical")
    assert ans.status == "answered"
    assert any(c.passage.tier == 2 for c in ans.citations)
    # tier-2 clinical evidence maps to legacy "approved", so it is NOT flagged unverified
    assert not any("NOT approved" in w for w in ans.warnings)
    # but the answer is marked as beyond FDA labeling
    assert any("not FDA drug labeling" in n for n in ans.limitations)


def test_pipeline_clinical_mode_abstains_without_source():
    system = TraceCDS([], clinical=None)
    ans = system.ask("anything", mode="clinical")
    assert ans.status == "abstained"
