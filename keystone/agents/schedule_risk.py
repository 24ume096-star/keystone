"""Specialist 4 — Schedule & delivery risk.

Joins the schedule (activities + logic) with the purchase-order register, forecasts each
item's delivery as a range (via the lead-time specialist or the vendor's promise), and finds
the items that will really hold up the project:

* Critical Path Method (forward + backward pass) gives each gating activity's late start, so
  'required on site' is the latest delivery that still meets the target finish.
* Monte Carlo (default 2,000 runs) samples every delivery from its P10/P50/P90 range and
  re-runs the forward pass, giving P50/P80/P90 finish dates and the probability of meeting the
  target.
* Criticality index = share of runs in which removing that item's delivery constraint would
  bring the finish date in. Expected delay = average days that item alone costs the finish.
* Warning signs from the register (stale vendor updates, moved promise dates, PO not released,
  optimistic quotes) each cite the register row, and map to concrete next actions.
"""
from __future__ import annotations

from collections import defaultdict, deque
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

import numpy as np

from ..common import Run, conf
from ..docs import Table, load_table
from ..schemas import (Activity, Citation, HumanReview, ItemRisk, LeadTimeEstimate, LeadTimeQuery, PurchaseItem,
                       ScheduleRiskReport, SuggestedAction, WarningSign)
from .lead_time import predict_lead_time


def _d(s) -> Optional[date]:
    return date.fromisoformat(s) if s else None


def load_activities(src: str | Path | Table | list) -> list[Activity]:
    if isinstance(src, list):
        return [a if isinstance(a, Activity) else Activity(**a) for a in src]
    t = src if isinstance(src, Table) else load_table(src)
    out = []
    for r in t.rows:
        preds = [p.strip() for p in (r.get("predecessors") or "").replace(",", ";").split(";") if p.strip()]
        out.append(Activity(activity_id=r["activity_id"], name=r.get("name", r["activity_id"]), duration_days=int(float(r.get("duration_days") or 0)),
                            predecessors=preds, lag_days=int(float(r.get("lag_days") or 0)), actual_start=_d(r.get("actual_start")),
                            actual_finish=_d(r.get("actual_finish")), is_milestone=int(float(r.get("duration_days") or 0)) == 0))
    return out


def load_items(src: str | Path | Table | list) -> list[PurchaseItem]:
    if isinstance(src, list):
        return [i if isinstance(i, PurchaseItem) else PurchaseItem(**i) for i in src]
    t = src if isinstance(src, Table) else load_table(src)
    out = []
    for i, r in enumerate(t.rows):
        attrs = {k: (float(r[k]) if k != "custom_level" else r[k]) for k in ("ampacity_a", "kva", "kw", "custom_level") if r.get(k)}
        out.append(PurchaseItem(
            item_id=r["item_id"], description=r.get("description", r["item_id"]), category=r["category"], vendor=r.get("vendor") or None,
            status=r["status"], gating_activity=r["gating_activity"], po_release_date=_d(r.get("po_release_date")),
            planned_release_date=_d(r.get("planned_release_date")), quoted_lead_weeks=float(r["quoted_lead_weeks"]) if r.get("quoted_lead_weeks") else None,
            promised_delivery_date=_d(r.get("promised_delivery_date")), last_vendor_update=_d(r.get("last_vendor_update")),
            promise_changes=int(r.get("promise_changes") or 0), attributes=attrs, citation=t.cite_row(i)))
    return out


def _topo(acts: dict[str, Activity]) -> list[str]:
    indeg = {k: 0 for k in acts}
    succ = defaultdict(list)
    for a in acts.values():
        for p in a.predecessors:
            if p not in acts:
                raise ValueError(f"Activity {a.activity_id} has unknown predecessor {p}")
            indeg[a.activity_id] += 1
            succ[p].append(a.activity_id)
    q = deque(k for k, v in indeg.items() if v == 0)
    order = []
    while q:
        k = q.popleft()
        order.append(k)
        for s in succ[k]:
            indeg[s] -= 1
            if indeg[s] == 0:
                q.append(s)
    if len(order) != len(acts):
        raise ValueError("Schedule logic has a cycle")
    return order


class Network:
    def __init__(self, acts: list[Activity], data_date: date):
        self.acts = {a.activity_id: a for a in acts}
        self.order = _topo(self.acts)
        self.dd = data_date
        self.succ = defaultdict(list)
        for a in acts:
            for p in a.predecessors:
                self.succ[p].append(a.activity_id)

    def day(self, d: date) -> int:
        return (d - self.dd).days

    def forward(self, material: dict[str, np.ndarray], n: int) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray]]:
        """material: activity_id -> earliest start (days from data date) per simulation."""
        ES, EF = {}, {}
        for k in self.order:
            a = self.acts[k]
            if a.actual_finish:
                ES[k] = np.full(n, self.day(a.actual_start or a.actual_finish), float)
                EF[k] = np.full(n, self.day(a.actual_finish), float)
                continue
            es = np.zeros(n)
            for p in a.predecessors:
                es = np.maximum(es, EF[p] + a.lag_days)
            if k in material:
                es = np.maximum(es, material[k])
            if a.actual_start:
                es = np.full(n, float(self.day(a.actual_start)))
                EF[k] = np.maximum(es + a.duration_days, 0)
            else:
                EF[k] = es + a.duration_days
            ES[k] = es
        return ES, EF

    def backward(self, finish_day: float) -> tuple[dict[str, float], dict[str, float]]:
        LS, LF = {}, {}
        for k in reversed(self.order):
            a = self.acts[k]
            lf = min((LS[s] - self.acts[s].lag_days for s in self.succ[k]), default=finish_day)
            LF[k] = lf
            LS[k] = lf - a.duration_days
        return LS, LF


def _forecast(item: PurchaseItem, dd: date, history, override: Optional[LeadTimeEstimate]) -> tuple[date, date, date, str, Optional[LeadTimeEstimate]]:
    if item.status == "delivered":
        d = item.promised_delivery_date or dd
        return d, d, d, "delivered", None
    if item.status == "shipped" and item.promised_delivery_date:
        p = item.promised_delivery_date
        return p - timedelta(days=2), p, p + timedelta(days=7), "in transit: vendor ship notice", None
    release = item.po_release_date or item.planned_release_date or (dd + timedelta(days=21))
    est = override
    if est is None:
        est = predict_lead_time(LeadTimeQuery(item_id=item.item_id, category=item.category, attributes=item.attributes,
                                              vendor=item.vendor, vendor_quoted_weeks=item.quoted_lead_weeks, order_date=release),
                                history=history, as_of=dd)
    if est.p50_weeks <= 0:
        if item.promised_delivery_date:
            p = item.promised_delivery_date
            return p, p + timedelta(days=14), p + timedelta(days=56), "vendor promise only (no history)", est
        p = release + timedelta(weeks=52)
        return p, p, p + timedelta(weeks=12), "placeholder 52 weeks: no history and no promise", est
    p10 = release + timedelta(weeks=est.p10_weeks)
    p50 = release + timedelta(weeks=est.p50_weeks)
    p90 = release + timedelta(weeks=est.p90_weeks)
    basis = f"release {release.isoformat()} + lead time P10/P50/P90 {est.p10_weeks:g}/{est.p50_weeks:g}/{est.p90_weeks:g} wks"
    if item.promised_delivery_date and item.status in ("released", "in_fabrication", "awarded", "submittal_review"):
        pr = item.promised_delivery_date
        p50 = max(p50, pr)
        p90 = max(p90, pr + timedelta(days=14))
        basis += f"; vendor promise {pr.isoformat()} (model used where later)"
    if item.promise_changes:
        p90 = p90 + timedelta(days=21 * item.promise_changes)
        basis += f"; P90 widened {3 * item.promise_changes} wks for {item.promise_changes} prior promise change(s)"
    p10 = min(p10, p50)
    return p10, p50, p90, basis, est


def _sample(rng, n, p10: int, p50: int, p90: int) -> np.ndarray:
    u = rng.uniform(0, 1, n)
    lo_slope = (p50 - p10) / 0.4
    hi_slope = (p90 - p50) / 0.4
    x = np.where(u < 0.5, p50 - (0.5 - u) * lo_slope, p50 + (u - 0.5) * hi_slope)
    # heavier right tail beyond P90, lighter left tail below P10
    x = np.where(u > 0.9, p90 + (u - 0.9) * hi_slope * 1.5, x)
    x = np.where(u < 0.1, p10 - (0.1 - u) * lo_slope * 0.5, x)
    return np.round(x)


def assess_schedule_risk(activities, items, data_date: date | str, target_finish: date | str | None = None,
                         history=None, forecasts: dict[str, LeadTimeEstimate] | None = None,
                         simulations: int = 2000, receiving_buffer_days: int = 7, seed: int = 7,
                         stale_days: int = 21) -> ScheduleRiskReport:
    run = Run("schedule_risk")
    dd = data_date if isinstance(data_date, date) else date.fromisoformat(data_date)
    target = target_finish if (target_finish is None or isinstance(target_finish, date)) else date.fromisoformat(target_finish)
    acts = load_activities(activities)
    its = load_items(items)
    net = Network(acts, dd)
    rng = np.random.default_rng(seed)
    n = simulations
    fc = {}
    for it in its:
        if it.gating_activity not in net.acts:
            run.warnings.append(f"{it.item_id}: gating activity {it.gating_activity} not in schedule; ignored")
            continue
        fc[it.item_id] = _forecast(it, dd, history, (forecasts or {}).get(it.item_id))
    active = [it for it in its if it.item_id in fc]

    def material(skip: Optional[str] = None, det: bool = False, draws: dict | None = None) -> dict[str, np.ndarray]:
        m: dict[str, np.ndarray] = {}
        for it in active:
            if it.item_id == skip:
                continue
            arr = np.full(n if not det else 1, float(net.day(fc[it.item_id][1]))) if det else draws[it.item_id]
            arr = arr + receiving_buffer_days
            m[it.gating_activity] = np.maximum(m.get(it.gating_activity, arr * 0), arr)
        return m

    # deterministic (P50) pass + backward pass to target
    _, EF_det = net.forward(material(det=True), 1)
    finish_det = max(float(v[0]) for v in EF_det.values())
    _, EF_free = net.forward({}, 1)
    finish_free = max(float(v[0]) for v in EF_free.values())
    back_to = net.day(target) if target else finish_free
    LS, _ = net.backward(back_to)
    ES_det, _ = net.forward(material(det=True), 1)

    # critical path (deterministic, P50 deliveries): zero-float chain relative to its own finish
    LS_own, _ = net.backward(finish_det)
    crit = [k for k in net.order if abs((LS_own[k] - ES_det[k][0])) < 0.5]

    # Monte Carlo
    draws = {it.item_id: _sample(rng, n, net.day(fc[it.item_id][0]), net.day(fc[it.item_id][1]), net.day(fc[it.item_id][2])) for it in active}
    _, EF = net.forward(material(draws=draws), n)
    finish = np.max(np.vstack(list(EF.values())), axis=0)
    p50f, p80f, p90f = (dd + timedelta(days=int(v)) for v in np.percentile(finish, [50, 80, 90]))
    prob = float(np.mean(finish <= net.day(target))) if target else None
    expected_lateness = float(np.mean(np.maximum(0, finish - net.day(target)))) if target else None

    risks: list[ItemRisk] = []
    for it in active:
        p10d, p50d, p90d, basis, est = fc[it.item_id]
        _, EFx = net.forward(material(skip=it.item_id, draws=draws), n)
        fin_x = np.max(np.vstack(list(EFx.values())), axis=0)
        delay = finish - fin_x
        crit_idx = float(np.mean(delay >= 1))
        if target:
            # days beyond the target finish that this item alone is responsible for
            t = net.day(target)
            exp_delay = float(np.mean(np.maximum(0, finish - t) - np.maximum(0, fin_x - t)))
        else:
            exp_delay = float(np.mean(delay))
        g = it.gating_activity
        req = dd + timedelta(days=int(LS[g] - receiving_buffer_days))
        slip50 = (p50d - req).days
        slip90 = (p90d - req).days
        tf = int(LS[g] - ES_det[g][0])
        signs: list[WarningSign] = []
        acts_out: list[SuggestedAction] = []
        cite = it.citation
        if it.status == "not_awarded":
            signs.append(WarningSign(kind="not_awarded", detail=f"Not yet awarded; planned release {(it.planned_release_date or dd).isoformat()}.", citation=cite))
        if it.status == "submittal_review":
            signs.append(WarningSign(kind="po_not_released", detail="Submittal still in review; fabrication has not started.", citation=cite))
        if it.last_vendor_update and (dd - it.last_vendor_update).days > stale_days:
            signs.append(WarningSign(kind="stale_vendor_update", detail=f"No vendor update for {(dd - it.last_vendor_update).days} days (last {it.last_vendor_update.isoformat()}).", citation=cite))
        if it.promise_changes >= 1:
            signs.append(WarningSign(kind="promise_moved", detail=f"Vendor promise date has moved {it.promise_changes} time(s).", citation=cite))
        if est is not None and est.quote_realism and est.quote_realism.startswith("optimistic"):
            signs.append(WarningSign(kind="optimistic_quote", detail=f"Quoted {est.vendor_quoted_weeks:g} wks is below P10 ({est.p10_weeks:g} wks) of comparable deliveries.",
                                     citation=est.sources[0] if est.sources else cite))
        if it.promised_delivery_date and it.promised_delivery_date < p50d - timedelta(days=14) and it.status != "shipped":
            signs.append(WarningSign(kind="promise_vs_forecast", detail=f"Vendor promise {it.promised_delivery_date.isoformat()} is {(p50d - it.promised_delivery_date).days} days earlier than the P50 forecast.", citation=cite))
        if crit_idx >= 0.3:
            signs.append(WarningSign(kind="drives_finish", detail=f"Drives the finish date in {crit_idx:.0%} of {n} simulations."))
        # actions
        if it.status == "not_awarded" and slip90 > 0:
            acts_out.append(SuggestedAction(action="Award and release this package now; ask the selected vendor to reserve a factory slot in writing.", why=f"P90 delivery is {slip90} days after the latest acceptable date.", urgency="now"))
        if it.status == "submittal_review" and slip90 > -30:
            acts_out.append(SuggestedAction(action="Fast-track submittal review (target 5 business days) and release for manufacture.", why="Every day in review is a day added to delivery.", urgency="this_week"))
        if any(s.kind == "stale_vendor_update" for s in signs):
            acts_out.append(SuggestedAction(action="Request a dated fabrication schedule and weekly progress photos from the vendor.", why="Silence from the vendor hides slips until it is too late to react.", urgency="this_week"))
        if it.promise_changes >= 2:
            acts_out.append(SuggestedAction(action="Escalate to vendor management; consider expediting fee or a factory visit.", why=f"Promise moved {it.promise_changes} times.", urgency="this_week"))
        if any(s.kind in ("optimistic_quote", "promise_vs_forecast") for s in signs):
            acts_out.append(SuggestedAction(action="Plan the schedule to the P80/P90 date, not the vendor promise.", why="Comparable orders from history ran longer than this promise.", urgency="this_week"))
        if slip50 > 0 and crit_idx >= 0.3:
            acts_out.append(SuggestedAction(action="Run the substitute check for equivalent products with shorter lead times, and look for resequencing (e.g. temporary power) to protect the finish.", why=f"P50 delivery already misses the need date by {slip50} days.", urgency="now"))
        elif slip90 > 0:
            acts_out.append(SuggestedAction(action="Identify a recovery option now (alternate source, temporary equipment, or resequencing).", why=f"Downside case misses the need date by {slip90} days.", urgency="this_month"))
        cites = [c for c in [cite] if c] + ((est.sources[:2]) if est else [])
        score = exp_delay + 0.5 * max(0, slip90) * crit_idx + 2 * len(signs)
        risks.append(ItemRisk(
            item_id=it.item_id, description=it.description, vendor=it.vendor, gating_activity=g,
            gating_activity_name=net.acts[g].name, required_on_site=req, forecast_p50=p50d, forecast_p90=p90d,
            slip_days_p50=slip50, slip_days_p90=slip90, total_float_days=tf, criticality_index=round(crit_idx, 3),
            expected_delay_days=round(exp_delay, 1), risk_score=round(score, 1), warning_signs=signs, actions=acts_out,
            forecast_basis=basis, citations=cites))
    risks.sort(key=lambda r: -r.risk_score)
    for i, r in enumerate(risks, 1):
        r.rank = i
    hr = HumanReview()
    if prob is not None and prob < 0.8:
        hr.add(f"Only {prob:.0%} probability of meeting target finish {target.isoformat()}; recovery decisions belong to the project manager.")
    for r in risks:
        if r.slip_days_p50 > 0:
            hr.add(f"{r.item_id} misses its need date at P50 by {r.slip_days_p50} days.")
    no_hist = [it.item_id for it in active if fc[it.item_id][3].startswith(("vendor promise only", "placeholder"))]
    if no_hist:
        hr.add("No lead-time history for: " + ", ".join(no_hist) + " (forecast uses vendor promise/placeholder).")
    ests = [fc[it.item_id][4] for it in active if fc[it.item_id][4] is not None]
    avg_conf = float(np.mean([e.confidence.score for e in ests])) if ests else 0.5
    return ScheduleRiskReport(
        meta=run.meta(), data_date=dd, target_finish=target, deterministic_finish=dd + timedelta(days=int(finish_det)),
        finish_p50=p50f, finish_p80=p80f, finish_p90=p90f, prob_meet_target=None if prob is None else round(prob, 3),
        expected_lateness_days=None if expected_lateness is None else round(expected_lateness, 1),
        critical_path=crit, items=risks, simulations=n,
        confidence=conf(0.25 + 0.7 * avg_conf - 0.1 * len(no_hist), f"CPM + {n}-run Monte Carlo; mean lead-time forecast confidence {avg_conf:.2f}; deliveries sampled independently."),
        human_review=hr)
