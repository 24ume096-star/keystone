import json
from datetime import date
from pathlib import Path

import pytest

from keystone.agents.bid_leveling import level_bids
from keystone.agents.compliance import check_compliance
from keystone.agents.lead_time import predict_lead_time
from keystone.agents.requirements import extract_requirements
from keystone.agents.schedule_risk import assess_schedule_risk
from keystone.agents.substitutes import check_substitutes
from keystone.common import verify_citation
from keystone.docs import load_document, load_table
from keystone.llm import LLM
from keystone.schemas import Citation, DocumentRef, LeadTimeQuery
from keystone.units import parse_quantities

ROOT = Path(__file__).resolve().parents[1]
S = ROOT / "data" / "sample" / "project_alpha"
SPEC = S / "spec_26_23_00.txt"


@pytest.fixture(scope="module")
def reqs():
    return extract_requirements(SPEC)


# ----------------------------------------------------------------------------- units
@pytest.mark.parametrize("text,value,unit", [
    ("100 kA symmetrical", 100000, "A"), ("100,000 A", 100000, "A"), ("65kAIC", 65000, "A"),
    ("480Y/277 V", 480, "V"), ("65 deg C", 65, "C"), ("Temperature rise 65 C", 65, "C"),
    ("rated 6000 A.", 6000, "A"), ("five (5) years", 1826.25, "days"), ("18 months", 547.875, "days"),
])
def test_units(text, value, unit):
    q = parse_quantities(text)[0]
    assert q.unit == unit and abs(q.value - value) < 1e-6


# ----------------------------------------------------------------------------- requirements
def test_requirements_extracted(reqs):
    got = {(r.parameter, r.value, tuple(r.values)) for r in reqs.requirements}
    assert ("sccr", 100000.0, ()) in got
    assert ("bus_ampacity", 5000.0, ()) in got
    assert ("standard", None, ("UL 1558",)) in got
    assert ("trip_functions", None, ("LSIG",)) in got
    temp = {r.parameter: r.operator for r in reqs.requirements if r.parameter in ("temperature_rise", "ambient_temperature")}
    assert temp == {"temperature_rise": "<=", "ambient_temperature": ">="}


def test_requirement_citations_are_real(reqs):
    doc = load_document(SPEC)
    for r in reqs.requirements:
        assert verify_citation(r.citation, doc), r.req_id


def test_pdf_and_text_agree():
    a = extract_requirements(S / "spec_26_23_00.pdf")
    b = extract_requirements(SPEC)
    key = lambda rs: {(r.parameter, r.value, tuple(r.values)) for r in rs.requirements}
    assert key(a) == key(b)


# ----------------------------------------------------------------------------- compliance
def test_compliant_submittal_is_approved(reqs):
    r = check_compliance(reqs, S / "submittals" / "apex_product_data.txt")
    assert r.recommended_action.value == "APPROVED"
    assert r.counts["DEVIATES"] == 0


def test_switchboard_substitution_is_caught(reqs):
    r = check_compliance(reqs, S / "submittals" / "brightline_product_data.txt")
    assert r.recommended_action.value == "REJECTED"
    std = next(i for i in r.items if i.requirement.values == ["UL 1558"])
    assert std.status.value == "DEVIATES" and "UL 891" in std.explanation
    trip = next(i for i in r.items if i.requirement.parameter == "trip_functions")
    assert trip.status.value == "DEVIATES" and "G" in trip.explanation
    sub = load_document(S / "submittals" / "brightline_product_data.txt")
    for i in r.items:
        for c in i.evidence:
            assert verify_citation(c, sub)


def test_wrong_label_never_counts_as_evidence():
    spec = "PART 2 - PRODUCTS\n2.1 RATINGS\nA. Short-circuit current rating: not less than 100 kA symmetrical."
    sub = "Interrupting rating: 100 kA\nBus bracing: 65 kA"
    r = check_compliance(DocumentRef(text=spec, doc_id="s"), DocumentRef(text=sub, doc_id="p"))
    item = next(i for i in r.items if i.requirement.parameter == "sccr")
    assert item.status.value == "DEVIATES" and item.found == "65 kA"


def test_conflicting_values_are_flagged_not_resolved():
    spec = "PART 2 - PRODUCTS\n2.1 RATINGS\nA. Main bus: rated 4000 A continuous."
    sub = "Main bus rating: 4000 A\nMain horizontal bus: 3000 A continuous"
    r = check_compliance(DocumentRef(text=spec, doc_id="s"), DocumentRef(text=sub, doc_id="p"))
    assert r.items[0].status.value == "NEEDS_REVIEW"
    assert r.human_review.required


# ----------------------------------------------------------------------------- bid leveling
@pytest.fixture(scope="module")
def leveled(reqs):
    return level_bids([S / "bids" / "apex_quote.txt", S / "bids" / "brightline_proposal.txt", S / "bids" / "cobalt_quotation.txt"],
                      spec=reqs, bidder_ids=["apex", "brightline", "cobalt"])


def test_hidden_exclusions(leveled):
    cells = {l.scope.scope_id: l.cells["brightline"] for l in leveled.matrix}
    for sid in ("freight", "offloading", "startup", "factory_testing"):
        assert cells[sid].status.value == "EXCLUDED" and cells[sid].hidden, sid
    assert cells["spare_parts"].status.value == "EXCLUDED" and not cells["spare_parts"].hidden


def test_plugs_are_never_invented(leveled):
    b = next(x for x in leveled.bidders if x.bidder_id == "brightline")
    plugs = {p.scope_id: p for p in b.plugs}
    assert plugs["freight"].amount is None and "freight" in b.unpriced_gaps
    assert plugs["startup"].amount == 35100  # median of apex 36,000 and cobalt 34,200
    c = next(x for x in leveled.bidders if x.bidder_id == "cobalt")
    assert {p.scope_id: p.amount for p in c.plugs}["factory_testing"] == 16900  # its own adder


def test_award_and_close_margin_handoff(leveled):
    assert leveled.recommendation.award_to == "cobalt"
    assert leveled.recommendation.margin_pct < 3
    assert leveled.human_review.required
    assert next(x for x in leveled.bidders if x.bidder_id == "brightline").disqualified


def test_bid_citations_are_real(leveled):
    docs = {d: load_document(S / "bids" / d) for d in ("apex_quote.txt", "brightline_proposal.txt", "cobalt_quotation.txt")}
    for line in leveled.matrix:
        for cell in line.cells.values():
            for c in cell.citations:
                assert verify_citation(c, docs[c.doc_id]), c


# ----------------------------------------------------------------------------- lead time
def test_lead_time_no_future_leakage():
    q = LeadTimeQuery(item_id="x", category="lv_switchgear", attributes={"ampacity_a": 4000}, vendor="Apex Power Systems", vendor_quoted_weeks=55)
    early = predict_lead_time(q, as_of=date(2024, 6, 1))
    late = predict_lead_time(q, as_of=date(2026, 12, 1))
    assert early.n_comparables < late.n_comparables
    t = load_table(ROOT / "data" / "sample" / "lead_time_history.csv")
    for c in early.sources:
        row = t.rows[c.line_start - 2]
        assert date.fromisoformat(row["order_date"]) < date(2024, 6, 1)


def test_lead_time_flags_optimistic_quote():
    e = predict_lead_time({"item_id": "x", "category": "lv_switchgear", "vendor": "Brightline Electrical Supply", "vendor_quoted_weeks": 42,
                           "attributes": {"ampacity_a": 5000, "custom_level": "engineered"}}, as_of=date(2026, 12, 1))
    assert e.quote_realism.startswith("optimistic") and e.p10_weeks < e.p50_weeks < e.p90_weeks
    assert e.human_review.required


def test_unknown_category_hands_off():
    e = predict_lead_time({"item_id": "x", "category": "chiller"}, as_of=date(2026, 12, 1))
    assert e.human_review.required and e.confidence.score <= 0.25


# ----------------------------------------------------------------------------- schedule
def test_cpm_and_monte_carlo():
    acts = [
        {"activity_id": "A", "name": "start", "duration_days": 0, "predecessors": []},
        {"activity_id": "B", "name": "prep", "duration_days": 10, "predecessors": ["A"]},
        {"activity_id": "C", "name": "set gear", "duration_days": 5, "predecessors": ["B"]},
        {"activity_id": "D", "name": "other path", "duration_days": 30, "predecessors": ["A"]},
        {"activity_id": "E", "name": "finish", "duration_days": 0, "predecessors": ["C", "D"]},
    ]
    items = [{"item_id": "G", "description": "gear", "category": "chiller", "status": "in_fabrication", "gating_activity": "C",
              "po_release_date": "2026-01-01", "promised_delivery_date": "2026-03-01"}]
    r = assess_schedule_risk(acts, items, "2026-01-01", "2026-04-15", simulations=500)
    assert r.items[0].item_id == "G"
    # gear needed: LS(C) = target(104) - 5 = 99 -> minus 7 days buffer -> day 92 = 2026-04-03
    assert r.items[0].required_on_site == date(2026, 4, 3)
    assert r.deterministic_finish >= date(2026, 3, 13)
    assert "C" in r.critical_path
    assert 0 <= r.prob_meet_target <= 1


def test_sample_schedule_ranks_generators_first():
    r = assess_schedule_risk(S / "schedule.csv", S / "po_register.csv", "2026-12-01", "2028-07-31", simulations=800)
    assert r.items[0].item_id == "GEN-2"
    kinds = {w.kind for w in r.items[0].warning_signs}
    assert {"stale_vendor_update", "promise_moved"} <= kinds


# ----------------------------------------------------------------------------- substitutes
def test_substitutes():
    r = check_substitutes(SPEC, [S / "alternates" / "ironwood_ic_lvs.txt", S / "alternates" / "delta_ridge_db6.txt"])
    v = {c.doc_id: c.verdict.value for c in r.candidates}
    assert v == {"ironwood_ic_lvs.txt": "EQUIVALENT", "delta_ridge_db6.txt": "NOT_EQUIVALENT"}
    assert r.candidates[0].product.startswith("Ironwood IC-LVS")


# ----------------------------------------------------------------------------- model guardrails
def test_llm_hallucinated_quote_is_rejected():
    """A model that invents a quote must not change the result; a grounded one may."""
    text = "PART 2 - PRODUCTS\n2.1 X\nA. The lineup shall be suitable for a site 1500 m above sea level."
    bad = LLM(transport=lambda s, u: json.dumps({"requirements": [{"parameter": "altitude", "operator": "<=", "value": 3000,
                                                                     "unit": "m", "values": [], "quote": "altitude up to 3000 m"}]}))
    r = extract_requirements(DocumentRef(text=text, doc_id="s"), llm=bad)
    assert not any(x.parameter == "altitude" for x in r.requirements)
    good = LLM(transport=lambda s, u: json.dumps({"requirements": [{"parameter": "other", "operator": "<=", "value": 1500,
                                                                      "unit": "m", "values": [], "quote": "suitable for a site 1500 m above sea level"}]}))
    r2 = extract_requirements(DocumentRef(text=text, doc_id="s"), llm=good)
    assert any(x.citation.verified and x.value == 1500 for x in r2.requirements)
    assert r2.meta.models and r2.meta.models[0].calls == 1


def test_citation_verifier_rejects_fabrication():
    doc = load_document(S / "bids" / "apex_quote.txt")
    assert verify_citation(Citation(doc_id=doc.doc_id, quote="Pricing valid for 60 days from date of quotation."), doc)
    assert not verify_citation(Citation(doc_id=doc.doc_id, quote="Pricing valid for 120 days from date of quotation."), doc)


# ----------------------------------------------------------------------------- composition + MCP
def test_package_review_end_to_end():
    from keystone.agents.package import review_package
    r = review_package(S / "project.yaml", simulations=600)
    assert r.decision.recommended_bidder == "apex"
    kinds = {x.kind for x in r.cross_checks}
    assert {"cheapest_bid_fails_spec", "price_vs_schedule_disagreement"} <= kinds
    assert r.human_review.required  # award always needs a person


def test_mcp_tools_registered():
    import asyncio
    from keystone.mcp_server import mcp
    tools = asyncio.run(mcp.list_tools())
    names = {t.name for t in tools}
    assert names == {"extract_requirements", "check_compliance", "level_bids", "predict_lead_time",
                     "assess_schedule_risk", "check_substitutes", "review_package"}
