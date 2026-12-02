"""Shared data contracts for every Keystone specialist.

Every agent takes and returns these Pydantic models, so one specialist's output can be
fed straight into another's input (and into Amber) without glue code. `keystone schemas`
exports them as JSON Schema into ./schemas.
"""
from __future__ import annotations

from datetime import date
from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

SCHEMA_VERSION = "keystone/1.0"


# --------------------------------------------------------------------------- provenance
class Citation(BaseModel):
    """A pointer to the exact place a fact came from. `quote` is verbatim source text."""

    doc_id: str
    quote: str = Field(description="Verbatim text from the source (verified by the grounding check).")
    page: Optional[int] = None
    line_start: Optional[int] = None
    line_end: Optional[int] = None
    locator: Optional[str] = Field(None, description="Human-readable locator, e.g. 'p.2 L14' or 'row 37'.")
    url: Optional[str] = None
    verified: bool = Field(False, description="True once the quote was found in the source document.")


class Confidence(BaseModel):
    score: float = Field(ge=0.0, le=1.0)
    rationale: str


class HumanReview(BaseModel):
    required: bool = False
    reasons: list[str] = Field(default_factory=list)

    def add(self, reason: str) -> None:
        self.required = True
        if reason not in self.reasons:
            self.reasons.append(reason)


class ModelUse(BaseModel):
    name: str
    provider: str
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    est_cost_usd: float = 0.0


class AgentMeta(BaseModel):
    agent: str
    agent_version: str = "1.0.0"
    schema_version: str = SCHEMA_VERSION
    run_id: str
    duration_ms: int = 0
    models: list[ModelUse] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class DocumentRef(BaseModel):
    """How callers pass documents in: a path on disk, or inline text."""

    doc_id: Optional[str] = None
    path: Optional[str] = None
    text: Optional[str] = None


# --------------------------------------------------------------------------- requirements
class ReqKind(str, Enum):
    NUMERIC = "numeric"
    CATEGORICAL = "categorical"
    STANDARD = "standard"
    PRESENCE = "presence"


class Requirement(BaseModel):
    req_id: str
    section: Optional[str] = None
    text: str
    parameter: str = Field(description="Normalized parameter key, e.g. 'sccr', 'bus_material'.")
    label: str = Field(description="Parameter as written in the spec.")
    kind: ReqKind
    operator: Literal[">=", "<=", "==", "in", "includes"] = "=="
    value: Optional[float] = Field(None, description="Numeric value in base units (V, A, Hz, mm, kg, C, VA, W, %, days).")
    unit: Optional[str] = Field(None, description="Base unit of `value`.")
    values: list[str] = Field(default_factory=list, description="Accepted categorical values / standards.")
    critical: bool = False
    citation: Citation


class RequirementSet(BaseModel):
    meta: AgentMeta
    spec_doc: str
    package: Optional[str] = None
    requirements: list[Requirement]
    scope_items: list["ScopeItem"] = Field(default_factory=list, description="Procurement scope the spec asks for (testing, training, warranty...).")
    confidence: Confidence
    human_review: HumanReview


# --------------------------------------------------------------------------- compliance
class ComplianceStatus(str, Enum):
    COMPLIES = "COMPLIES"
    DEVIATES = "DEVIATES"
    MISSING = "MISSING"
    NEEDS_REVIEW = "NEEDS_REVIEW"


class ComplianceItem(BaseModel):
    requirement: Requirement
    status: ComplianceStatus
    found: Optional[str] = Field(None, description="What the submittal states, verbatim-normalized.")
    explanation: str
    evidence: list[Citation] = Field(default_factory=list, description="Submittal citations.")
    confidence: Confidence


class SubmittalAction(str, Enum):
    APPROVED = "APPROVED"
    APPROVED_AS_NOTED = "APPROVED_AS_NOTED"
    REVISE_AND_RESUBMIT = "REVISE_AND_RESUBMIT"
    REJECTED = "REJECTED"


class ComplianceReport(BaseModel):
    meta: AgentMeta
    spec_doc: str
    submittal_doc: str
    items: list[ComplianceItem]
    counts: dict[str, int]
    critical_deviations: list[str] = Field(default_factory=list, description="req_ids")
    recommended_action: SubmittalAction
    confidence: Confidence
    human_review: HumanReview


# --------------------------------------------------------------------------- bid leveling
class ScopeItem(BaseModel):
    scope_id: str
    name: str
    critical: bool = False
    source: Literal["spec", "taxonomy", "caller"] = "taxonomy"
    citation: Optional[Citation] = None


class ScopeStatus(str, Enum):
    INCLUDED = "INCLUDED"
    EXCLUDED = "EXCLUDED"
    QUALIFIED = "QUALIFIED"
    SILENT = "SILENT"


class ScopeCell(BaseModel):
    status: ScopeStatus
    price: Optional[float] = Field(None, description="Itemized price stated by this bidder for this scope, if any.")
    optional_adder: bool = False
    hidden: bool = Field(False, description="Exclusion found outside the bid's Exclusions section.")
    citations: list[Citation] = Field(default_factory=list)
    confidence: float = 1.0


class ScopeLine(BaseModel):
    scope: ScopeItem
    cells: dict[str, ScopeCell] = Field(description="bidder_id -> cell")


class ConditionCategory(str, Enum):
    VALIDITY = "validity"
    ESCALATION = "escalation"
    TARIFF = "tariff"
    FREIGHT = "freight"
    PAYMENT = "payment"
    WARRANTY = "warranty"
    LIABILITY = "liability"
    LEAD_TIME = "lead_time"
    DEVIATION = "deviation"
    OTHER = "other"


class Condition(BaseModel):
    category: ConditionCategory
    text: str
    severity: Literal["low", "medium", "high"]
    why: str
    citation: Citation


class Plug(BaseModel):
    scope_id: str
    amount: Optional[float] = Field(None, description="None = no defensible basis; needs estimator input.")
    basis: str
    citations: list[Citation] = Field(default_factory=list)


class BidSummary(BaseModel):
    bidder_id: str
    vendor_name: Optional[str] = None
    doc_id: str
    base_price: Optional[float] = None
    currency: str = "USD"
    base_price_citation: Optional[Citation] = None
    plugs: list[Plug] = Field(default_factory=list)
    leveled_price: Optional[float] = Field(None, description="Base + priced plugs. A lower bound when unpriced_gaps is non-empty.")
    unpriced_gaps: list[str] = Field(default_factory=list)
    quoted_lead_time_weeks: Optional[tuple[float, float]] = None
    lead_time_citation: Optional[Citation] = None
    conditions: list[Condition] = Field(default_factory=list)
    declared_deviations: list[Condition] = Field(default_factory=list)
    compliance_action: Optional[SubmittalAction] = None
    undeclared_deviations: list[str] = Field(default_factory=list, description="Deviations compliance found that the bid did not declare.")
    risk_points: float = 0.0
    risk_notes: list[str] = Field(default_factory=list)
    disqualified: bool = False
    rank: Optional[int] = None


class AwardRecommendation(BaseModel):
    award_to: Optional[str]
    runner_up: Optional[str] = None
    margin_pct: Optional[float] = None
    reasons: list[str]
    citations: list[Citation] = Field(default_factory=list)


class BidLevelingReport(BaseModel):
    meta: AgentMeta
    package: Optional[str]
    bidders: list[BidSummary]
    matrix: list[ScopeLine]
    recommendation: AwardRecommendation
    confidence: Confidence
    human_review: HumanReview


# --------------------------------------------------------------------------- lead time
class LeadTimeQuery(BaseModel):
    item_id: str
    category: str = Field(description="e.g. lv_switchgear, mv_switchgear, ups, generator, pad_transformer, ats, busway, chiller")
    attributes: dict[str, Any] = Field(default_factory=dict, description="ampacity_a, voltage_v, kva, kw, custom_level (standard|configured|engineered)")
    vendor: Optional[str] = None
    vendor_quoted_weeks: Optional[float] = None
    order_date: Optional[date] = None


class Driver(BaseModel):
    factor: str
    effect_weeks: float
    explanation: str


class LeadTimeEstimate(BaseModel):
    meta: AgentMeta
    item_id: str
    category: str
    p10_weeks: float
    p50_weeks: float
    p90_weeks: float
    p10_date: Optional[date] = None
    p50_date: Optional[date] = None
    p90_date: Optional[date] = None
    vendor_quoted_weeks: Optional[float] = None
    quote_realism: Optional[str] = Field(None, description="How the vendor quote compares to the predicted range.")
    n_comparables: int
    effective_n: float
    method: str
    drivers: list[Driver] = Field(default_factory=list)
    sources: list[Citation] = Field(default_factory=list)
    confidence: Confidence
    human_review: HumanReview


# --------------------------------------------------------------------------- schedule risk
class Activity(BaseModel):
    activity_id: str
    name: str
    duration_days: int
    predecessors: list[str] = Field(default_factory=list)
    lag_days: int = 0
    actual_start: Optional[date] = None
    actual_finish: Optional[date] = None
    is_milestone: bool = False


class PurchaseItem(BaseModel):
    item_id: str
    description: str
    category: str
    vendor: Optional[str] = None
    status: Literal["not_awarded", "awarded", "submittal_review", "released", "in_fabrication", "shipped", "delivered"]
    gating_activity: str
    po_release_date: Optional[date] = None
    planned_release_date: Optional[date] = None
    quoted_lead_weeks: Optional[float] = None
    promised_delivery_date: Optional[date] = None
    last_vendor_update: Optional[date] = None
    promise_changes: int = 0
    attributes: dict[str, Any] = Field(default_factory=dict)
    citation: Optional[Citation] = None


class WarningSign(BaseModel):
    kind: str
    detail: str
    citation: Optional[Citation] = None


class SuggestedAction(BaseModel):
    action: str
    why: str
    urgency: Literal["now", "this_week", "this_month"]


class ItemRisk(BaseModel):
    item_id: str
    description: str
    vendor: Optional[str]
    gating_activity: str
    gating_activity_name: str
    required_on_site: date
    forecast_p50: date
    forecast_p90: date
    slip_days_p50: int
    slip_days_p90: int
    total_float_days: int
    criticality_index: float = Field(description="Share of Monte Carlo runs in which this item drives the finish date.")
    expected_delay_days: float
    risk_score: float
    rank: int = 0
    warning_signs: list[WarningSign] = Field(default_factory=list)
    actions: list[SuggestedAction] = Field(default_factory=list)
    forecast_basis: str
    citations: list[Citation] = Field(default_factory=list)


class ScheduleRiskReport(BaseModel):
    meta: AgentMeta
    data_date: date
    target_finish: Optional[date]
    deterministic_finish: date
    finish_p50: date
    finish_p80: date
    finish_p90: date
    prob_meet_target: Optional[float]
    expected_lateness_days: Optional[float] = Field(None, description="Mean days past target finish across simulations.")
    critical_path: list[str]
    items: list[ItemRisk]
    simulations: int
    confidence: Confidence
    human_review: HumanReview


# --------------------------------------------------------------------------- substitutes
class SubstituteVerdict(str, Enum):
    EQUIVALENT = "EQUIVALENT"
    EQUIVALENT_WITH_NOTES = "EQUIVALENT_WITH_NOTES"
    NOT_EQUIVALENT = "NOT_EQUIVALENT"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"


class SubstituteCandidate(BaseModel):
    doc_id: str
    product: Optional[str] = Field(None, description="Product name exactly as written in the candidate document.")
    product_citation: Optional[Citation] = None
    verdict: SubstituteVerdict
    counts: dict[str, int]
    critical_gaps: list[str]
    notes: list[str]
    score: float
    compliance: ComplianceReport


class SubstituteReport(BaseModel):
    meta: AgentMeta
    spec_doc: str
    candidates: list[SubstituteCandidate]
    best: Optional[str]
    confidence: Confidence
    human_review: HumanReview


# --------------------------------------------------------------------------- package (composition)
class CrossCheck(BaseModel):
    kind: str
    bidder_id: Optional[str] = None
    finding: str
    agents: list[str]
    severity: Literal["info", "warning", "blocker"]
    citations: list[Citation] = Field(default_factory=list)


class TraceStep(BaseModel):
    step: int
    agent: str
    purpose: str
    inputs: list[str]
    output_summary: str
    duration_ms: int


class BidderOutlook(BaseModel):
    bidder_id: str
    vendor_name: Optional[str]
    leveled_price: Optional[float]
    unpriced_gaps: int
    compliance_action: Optional[SubmittalAction]
    lead_time_p50_weeks: Optional[float]
    lead_time_p90_weeks: Optional[float]
    finish_p80: Optional[date]
    expected_delay_days: Optional[float]
    delay_cost: Optional[float]
    risk_adjusted_cost: Optional[float]
    eligible: bool
    notes: list[str]


class PackageDecision(BaseModel):
    recommended_bidder: Optional[str]
    action: str
    why: list[str]
    blockers: list[str]
    requires_human_approval: bool = True


class PackageReview(BaseModel):
    meta: AgentMeta
    package: str
    requirements: RequirementSet
    bid_leveling: BidLevelingReport
    compliance: dict[str, ComplianceReport]
    lead_times: dict[str, LeadTimeEstimate]
    schedule: dict[str, ScheduleRiskReport]
    outlook: list[BidderOutlook]
    cross_checks: list[CrossCheck]
    decision: PackageDecision
    trace: list[TraceStep]
    confidence: Confidence
    human_review: HumanReview


RequirementSet.model_rebuild()

ALL_MODELS = {
    "Citation": Citation,
    "RequirementSet": RequirementSet,
    "ComplianceReport": ComplianceReport,
    "BidLevelingReport": BidLevelingReport,
    "LeadTimeQuery": LeadTimeQuery,
    "LeadTimeEstimate": LeadTimeEstimate,
    "PurchaseItem": PurchaseItem,
    "Activity": Activity,
    "ScheduleRiskReport": ScheduleRiskReport,
    "SubstituteReport": SubstituteReport,
    "PackageReview": PackageReview,
}
