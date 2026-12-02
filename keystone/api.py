"""HTTP API (FastAPI) exposing the same tools as the MCP server.  keystone api  ->  :8000/docs"""
from __future__ import annotations

from typing import Optional

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from . import service

app = FastAPI(title="Keystone specialist agents", version="1.0.0",
              description="Bid leveling, spec compliance, lead time, schedule risk and substitute checks for construction procurement.")


class SpecIn(BaseModel):
    spec: str


class ComplianceIn(BaseModel):
    spec: str
    submittal: str


class BidsIn(BaseModel):
    bids: list[str]
    spec: Optional[str] = None
    bidder_ids: Optional[list[str]] = None
    submittals: Optional[dict[str, str]] = None
    plug_overrides: Optional[dict[str, dict[str, float]]] = None


class LeadIn(BaseModel):
    category: str
    attributes: Optional[dict] = None
    vendor: Optional[str] = None
    vendor_quoted_weeks: Optional[float] = None
    order_date: Optional[str] = None
    history: Optional[str] = None
    as_of: Optional[str] = None
    item_id: str = "item"


class SchedIn(BaseModel):
    schedule: str
    po_register: str
    data_date: str
    target_finish: Optional[str] = None
    history: Optional[str] = None
    simulations: int = 2000


class SubsIn(BaseModel):
    spec: str
    candidates: list[str]


class PackageIn(BaseModel):
    project: str
    simulations: int = 1500


@app.get("/", response_class=HTMLResponse)
def index():
    """Open http://localhost:8000/ to see the sample package brief rendered live."""
    from pathlib import Path

    from .agents.package import review_package
    from .report import render
    from .common import repo_root
    sample = repo_root() / "data" / "sample" / "project_alpha" / "project.yaml"
    return render(review_package(sample))


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/requirements")
def requirements(x: SpecIn):
    return service.extract_requirements(x.spec)


@app.post("/compliance")
def compliance(x: ComplianceIn):
    return service.check_compliance(x.spec, x.submittal)


@app.post("/bid-leveling")
def bid_leveling(x: BidsIn):
    return service.level_bids(x.bids, x.spec, x.bidder_ids, x.submittals, x.plug_overrides)


@app.post("/lead-time")
def lead_time(x: LeadIn):
    return service.predict_lead_time(**x.model_dump())


@app.post("/schedule-risk")
def schedule_risk(x: SchedIn):
    return service.assess_schedule_risk(**x.model_dump())


@app.post("/substitutes")
def substitutes(x: SubsIn):
    return service.check_substitutes(x.spec, x.candidates)


@app.post("/package")
def package(x: PackageIn):
    return service.review_package(x.project, None, x.simulations)


@app.post("/package/report", response_class=HTMLResponse)
def package_report(x: PackageIn):
    from .agents.package import review_package
    from .report import render
    return render(review_package(x.project, simulations=x.simulations))
