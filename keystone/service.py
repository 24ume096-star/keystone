"""One function per tool, shared by the MCP server, the HTTP API and the CLI, so all three
surfaces behave identically. Every function takes plain JSON-able arguments (document
paths or inline text) and returns the specialist's structured report (a Pydantic model,
so MCP clients also receive its JSON output schema)."""
from __future__ import annotations

from datetime import date
from typing import Any, Optional

from .agents.bid_leveling import level_bids as _level
from .agents.compliance import check_compliance as _check
from .agents.lead_time import predict_lead_time as _lead
from .agents.package import review_package as _package
from .agents.requirements import extract_requirements as _extract
from .agents.schedule_risk import assess_schedule_risk as _sched
from .agents.substitutes import check_substitutes as _subs
from .schemas import (BidLevelingReport, ComplianceReport, DocumentRef, LeadTimeEstimate, LeadTimeQuery, PackageReview,
                      RequirementSet, ScheduleRiskReport, SubstituteReport)


def _doc(x: Any) -> DocumentRef:
    if isinstance(x, dict):
        return DocumentRef(**x)
    s = str(x)
    if "\n" in s or len(s) > 1024:
        return DocumentRef(text=s)
    return DocumentRef(path=s)


def extract_requirements(spec: str) -> RequirementSet:
    return _extract(_doc(spec))


def check_compliance(spec: str, submittal: str) -> ComplianceReport:
    return _check(_doc(spec), _doc(submittal))


def level_bids(bids: list[str], spec: Optional[str] = None, bidder_ids: Optional[list[str]] = None,
               submittals: Optional[dict[str, str]] = None, plug_overrides: Optional[dict[str, dict[str, float]]] = None) -> BidLevelingReport:
    rs = _extract(_doc(spec)) if spec else None
    comp = {b: _check(rs, _doc(p)) for b, p in (submittals or {}).items()} if (rs and submittals) else None
    return _level([_doc(b) for b in bids], spec=rs, compliance=comp, plug_overrides=plug_overrides,
                  bidder_ids=bidder_ids)


def predict_lead_time(category: str, attributes: Optional[dict] = None, vendor: Optional[str] = None,
                      vendor_quoted_weeks: Optional[float] = None, order_date: Optional[str] = None,
                      history: Optional[str] = None, as_of: Optional[str] = None, item_id: str = "item") -> LeadTimeEstimate:
    q = LeadTimeQuery(item_id=item_id, category=category, attributes=attributes or {}, vendor=vendor,
                      vendor_quoted_weeks=vendor_quoted_weeks, order_date=date.fromisoformat(order_date) if order_date else None)
    return _lead(q, history=history, as_of=date.fromisoformat(as_of) if as_of else None)


def assess_schedule_risk(schedule: str, po_register: str, data_date: str, target_finish: Optional[str] = None,
                         history: Optional[str] = None, simulations: int = 2000) -> ScheduleRiskReport:
    return _sched(schedule, po_register, data_date, target_finish, history=history, simulations=simulations)


def check_substitutes(spec: str, candidates: list[str]) -> SubstituteReport:
    return _subs(_doc(spec), [_doc(c) for c in candidates])


def review_package(project: str, report_path: Optional[str] = None, simulations: int = 1500) -> PackageReview:
    r = _package(project, simulations=simulations)
    if report_path:
        from .report import render
        with open(report_path, "w", encoding="utf-8") as f:
            f.write(render(r))
        r.meta.warnings.append(f"HTML brief written to {report_path}")
    return r
