"""Keystone as an MCP server, so Amber (or Claude Desktop, or any MCP client) can call each
specialist on its own. Run:  keystone mcp          (stdio)
                             keystone mcp --http   (streamable HTTP on :8765)
"""
from __future__ import annotations

from typing import Optional

from . import service
from .schemas import (BidLevelingReport, ComplianceReport, LeadTimeEstimate, PackageReview, RequirementSet,
                      ScheduleRiskReport, SubstituteReport)

try:  # mcp >= 2
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server  # type: ignore

INSTRUCTIONS = """Keystone: specialist procurement agents for construction equipment packages.
Documents can be passed as a file path or as inline text. Every answer is structured JSON
with citations (doc, page, line or data row), a confidence score, and a human_review block:
if human_review.required is true, show the reasons to a person before acting.
Typical chain: extract_requirements -> check_compliance (per submittal) -> level_bids ->
predict_lead_time -> assess_schedule_risk; or call review_package to run the whole chain."""

mcp = _Server("keystone", instructions=INSTRUCTIONS)


@mcp.tool()
def extract_requirements(spec: str) -> RequirementSet:
    """Turn a CSI-format spec section (path or text; PDF/DOCX/TXT) into structured, cited requirements
    (parameter, operator, value in base units, criticality) plus the procurement scope baseline."""
    return service.extract_requirements(spec)


@mcp.tool()
def check_compliance(spec: str, submittal: str) -> ComplianceReport:
    """Check a supplier submittal / product data sheet against the spec, requirement by requirement:
    COMPLIES / DEVIATES / MISSING / NEEDS_REVIEW, citing both documents, with a recommended submittal action."""
    return service.check_compliance(spec, submittal)


@mcp.tool()
def level_bids(bids: list[str], spec: Optional[str] = None, bidder_ids: Optional[list[str]] = None,
               submittals: Optional[dict[str, str]] = None, plug_overrides: Optional[dict[str, dict[str, float]]] = None) -> BidLevelingReport:
    """Level bids on a common scope (from the spec when given): included/excluded/qualified/silent per bidder,
    hidden exclusions, commercial conditions, defensible plugs for gaps, and an award recommendation.
    `submittals` maps bidder_id -> submittal path to disqualify non-compliant products.
    `plug_overrides` maps bidder_id -> {scope_id: amount} for estimator allowances."""
    return service.level_bids(bids, spec, bidder_ids, submittals, plug_overrides)


@mcp.tool()
def predict_lead_time(category: str, attributes: Optional[dict] = None, vendor: Optional[str] = None,
                      vendor_quoted_weeks: Optional[float] = None, order_date: Optional[str] = None,
                      history: Optional[str] = None, as_of: Optional[str] = None, item_id: str = "item") -> LeadTimeEstimate:
    """Predict a delivery range (P10/P50/P90 weeks and dates) for an equipment item from order history,
    with drivers and the history rows used. category: lv_switchgear, mv_switchgear, pad_transformer, generator, ups.
    attributes: ampacity_a / kva / kw, custom_level (standard|configured|engineered). Dates ISO yyyy-mm-dd."""
    return service.predict_lead_time(category, attributes, vendor, vendor_quoted_weeks, order_date, history, as_of, item_id)


@mcp.tool()
def assess_schedule_risk(schedule: str, po_register: str, data_date: str, target_finish: Optional[str] = None,
                         history: Optional[str] = None, simulations: int = 2000) -> ScheduleRiskReport:
    """Rank the purchase items that will really hold up the project: CPM + Monte Carlo over delivery ranges,
    criticality index, expected delay vs target, warning signs from the PO register, and next actions."""
    return service.assess_schedule_risk(schedule, po_register, data_date, target_finish, history, simulations)


@mcp.tool()
def check_substitutes(spec: str, candidates: list[str]) -> SubstituteReport:
    """Judge whether alternate products (candidate data sheets) are true equivalents to the spec, and rank them."""
    return service.check_substitutes(spec, candidates)


@mcp.tool()
def review_package(project: str, report_path: Optional[str] = None, simulations: int = 1500) -> PackageReview:
    """Run the whole chain for one package from a project.yaml (spec, bids, submittals, schedule, PO register,
    history, target finish, cost of delay) and return the decision, cross-checks and full trace.
    Optionally writes an HTML brief to report_path."""
    return service.review_package(project, report_path, simulations)


def main(http: bool = False, port: int = 8765, host: str = "127.0.0.1") -> None:
    if http:
        try:
            mcp.run("streamable-http", host=host, port=port)
        except TypeError:  # mcp 1.x configures host/port via settings
            mcp.settings.host, mcp.settings.port = host, port
            mcp.run("streamable-http")
    else:
        mcp.run("stdio")


if __name__ == "__main__":
    main()
