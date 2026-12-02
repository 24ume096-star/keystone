"""Specialist 3 — Lead-time prediction (honest ranges, not single guesses).

Model: delivered lead time = quoted lead time x slip ratio.
* The *quote level* comes from the vendor's actual quote when we have it, else from what
  comparable items were quoted recently (open orders count: their quotes are known even
  though they have not delivered, which avoids the right-censoring trap where only short
  recent orders have 'actuals').
* The *slip ratio* (actual / quoted) comes from delivered comparable orders, weighted by spec
  similarity and recency, and shifted toward the vendor's own track record when there is
  enough of it.
* Monte Carlo over both gives P10 / P50 / P90 weeks and dates. Small samples get wider
  ranges (kernel jitter shrinks with effective sample size).
Every estimate cites the history rows it used. With no history for a category it falls back
to a public market range with low confidence and hands off to a person.
"""
from __future__ import annotations

import math
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

import numpy as np
import yaml

from ..common import Run, conf, repo_root
from ..docs import Table, load_table
from ..schemas import Citation, Driver, HumanReview, LeadTimeEstimate, LeadTimeQuery

ROOT = repo_root()
DEFAULT_HISTORY = ROOT / "data" / "sample" / "lead_time_history.csv"
ANCHORS = ROOT / "data" / "market" / "lead_time_anchors.yaml"
LEVELS = ["standard", "configured", "engineered"]


def _f(x) -> Optional[float]:
    try:
        return float(x) if x not in (None, "") else None
    except ValueError:
        return None


def _size(attrs: dict) -> Optional[float]:
    for k in ("ampacity_a", "kva", "kw"):
        v = _f(attrs.get(k))
        if v:
            return v
    return None


def _wquant(x: np.ndarray, w: np.ndarray, qs) -> np.ndarray:
    o = np.argsort(x)
    x, w = x[o], w[o]
    c = np.cumsum(w) - 0.5 * w
    c /= w.sum()
    return np.interp(qs, c, x)


def _neff(w: np.ndarray) -> float:
    return float(w.sum() ** 2 / (w ** 2).sum()) if len(w) and w.sum() > 0 else 0.0


class History:
    def __init__(self, table: Table):
        self.t = table
        r = table.rows
        self.cat = np.array([x.get("category", "") for x in r])
        self.vendor = np.array([x.get("vendor", "") for x in r])
        self.od = np.array([date.fromisoformat(x["order_date"]) if x.get("order_date") else date(1900, 1, 1) for x in r])
        self.quoted = np.array([_f(x.get("quoted_weeks")) or np.nan for x in r], dtype=float)
        self.actual = np.array([_f(x.get("actual_weeks")) or np.nan for x in r], dtype=float)
        self.size = np.array([_size(x) or np.nan for x in r], dtype=float)
        self.level = np.array([x.get("custom_level", "") for x in r])


def _weights(h: History, q: LeadTimeQuery, as_of: date, idx: np.ndarray, halflife: float = 365.0) -> np.ndarray:
    age = np.array([(as_of - d).days for d in h.od[idx]], dtype=float)
    w = 0.5 ** (np.clip(age, 0, None) / halflife)
    size = _size(q.attributes)
    if size:
        s = h.size[idx]
        sim = np.where(np.isnan(s), 0.5, np.exp(-np.abs(np.log(np.where(np.isnan(s), size, s) / size)) / 0.35))
        w = w * sim
    lvl = q.attributes.get("custom_level")
    if lvl in LEVELS:
        d = np.array([abs(LEVELS.index(l) - LEVELS.index(lvl)) if l in LEVELS else 1 for l in h.level[idx]])
        w = w * np.choose(np.clip(d, 0, 2), [1.0, 0.35, 0.1])
    return w


def _fallback(run: Run, q: LeadTimeQuery, start: date) -> LeadTimeEstimate:
    anchors = yaml.safe_load(ANCHORS.read_text()) if ANCHORS.exists() else {}
    a = anchors.get(q.category)
    hr = HumanReview()
    hr.add(f"No order history for category '{q.category}'.")
    if not a:
        hr.add("No public market range either: lead time must come from the vendor and a person.")
        return LeadTimeEstimate(meta=run.meta(), item_id=q.item_id, category=q.category, p10_weeks=0, p50_weeks=0, p90_weeks=0,
                                n_comparables=0, effective_n=0, method="none: no data", vendor_quoted_weeks=q.vendor_quoted_weeks,
                                confidence=conf(0.0, "No data."), human_review=hr)
    lo, hi = float(a["low"]), float(a["high"])
    mid = (lo + hi) / 2
    src = [Citation(doc_id="lead_time_anchors.yaml", quote=a["note"], url=u, locator=q.category, verified=True) for u in a.get("sources", [])]
    return LeadTimeEstimate(
        meta=run.meta(), item_id=q.item_id, category=q.category, p10_weeks=lo, p50_weeks=mid, p90_weeks=hi,
        p10_date=start + timedelta(weeks=lo), p50_date=start + timedelta(weeks=mid), p90_date=start + timedelta(weeks=hi),
        vendor_quoted_weeks=q.vendor_quoted_weeks, n_comparables=0, effective_n=0,
        method="Public market range (no project history). Treat as a planning range only.", sources=src,
        confidence=conf(0.25, "Generic public range; not specific to this vendor or spec."), human_review=hr)


JITTER = (0.01, 0.10)  # kernel width = floor + term / sqrt(n_eff); chosen on a validation window (orders 2024-07..2025-06) for ~80-85% P10-P90 coverage, then tested on later orders


def predict_lead_time(query: LeadTimeQuery | dict, history: str | Path | Table | None = None,
                      as_of: date | None = None, samples: int = 6000, seed: int = 11,
                      jitter: tuple[float, float] | None = None) -> LeadTimeEstimate:
    run = Run("lead_time")
    q = query if isinstance(query, LeadTimeQuery) else LeadTimeQuery(**query)
    as_of = as_of or date.today()
    start = q.order_date or as_of
    table = history if isinstance(history, Table) else load_table(history or DEFAULT_HISTORY)
    h = History(table)
    # only information available at as_of: orders placed before it; actuals only if delivered by it
    placed = np.array([d < as_of for d in h.od])
    delivered_by = np.array([(not np.isnan(a)) and (d + timedelta(weeks=float(a)) <= as_of) for d, a in zip(h.od, h.actual)])
    in_cat = (h.cat == q.category) & placed
    if in_cat.sum() == 0:
        return _fallback(run, q, start)
    rng = np.random.default_rng(seed)

    # ---------------- slip ratios from delivered comparables
    d_idx = np.where(in_cat & delivered_by & ~np.isnan(h.quoted))[0]
    hr = HumanReview()
    if len(d_idx) < 3:
        return _fallback(run, q, start)
    ratio = h.actual[d_idx] / h.quoted[d_idx]
    w_cat = _weights(h, q, as_of, d_idx, halflife=540)
    vend_mask = (h.vendor[d_idx] == q.vendor) if q.vendor else np.zeros(len(d_idx), bool)
    n_v = int(vend_mask.sum())
    if n_v >= 5:
        mix = min(0.85, n_v / (n_v + 6))
        w_slip = w_cat * np.where(vend_mask, mix / max(w_cat[vend_mask].sum(), 1e-9), (1 - mix) / max(w_cat[~vend_mask].sum(), 1e-9))
    else:
        w_slip = w_cat.copy()
        if q.vendor:
            hr.add(f"Only {n_v} delivered order(s) from {q.vendor} in this category; using category-wide delivery behaviour.")
    neff_slip = _neff(w_slip)

    # ---------------- quote level
    q_idx = np.where(in_cat & ~np.isnan(h.quoted))[0]
    w_q = _weights(h, q, as_of, q_idx, halflife=180)
    if q.vendor_quoted_weeks:
        quotes = np.full(samples, float(q.vendor_quoted_weeks))
        quote_basis = f"vendor quote of {q.vendor_quoted_weeks:g} weeks"
    else:
        pick = rng.choice(q_idx, size=samples, p=w_q / w_q.sum())
        quotes = h.quoted[pick]
        quote_basis = f"recent quotes for comparable items (effective n={_neff(w_q):.0f})"

    # ---------------- Monte Carlo
    picks = rng.choice(len(d_idx), size=samples, p=w_slip / w_slip.sum())
    j0, j1 = jitter or JITTER
    noise = rng.normal(0, j0 + j1 / math.sqrt(max(neff_slip, 1)), samples)
    sim = quotes * np.clip(ratio[picks] + noise, 0.75, None)
    p10, p50, p90 = (float(round(v, 1)) for v in np.percentile(sim, [10, 50, 90]))

    # ---------------- drivers (each a separate, checkable comparison)
    drivers: list[Driver] = []
    cat_ratio = float(_wquant(ratio, w_cat, 0.5))
    if n_v >= 3:
        v_ratio = float(np.median(ratio[vend_mask]))
        ref_q = float(np.median(quotes))
        drivers.append(Driver(factor="vendor delivery record",
                              effect_weeks=round((v_ratio - cat_ratio) * ref_q, 1),
                              explanation=f"{q.vendor} delivered at a median {v_ratio:.2f}x its quotes over {n_v} orders, vs {cat_ratio:.2f}x for the category."))
    recent_q = q_idx[np.array([(as_of - d).days <= 180 for d in h.od[q_idx]])]
    if len(recent_q) >= 5:
        mkt = float(_wquant(h.quoted[recent_q], _weights(h, q, as_of, recent_q, 180), 0.5))
        if q.vendor_quoted_weeks:
            drivers.append(Driver(factor="quote vs market", effect_weeks=round(q.vendor_quoted_weeks - mkt, 1),
                                  explanation=f"Quote of {q.vendor_quoted_weeks:g} wks vs {mkt:.0f} wks median recent quote for comparable specs ({len(recent_q)} orders, last 6 months)."))
        older = q_idx[np.array([180 < (as_of - d).days <= 540 for d in h.od[q_idx]])]
        if len(older) >= 5:
            old = float(np.median(h.quoted[older]))
            allrec = float(np.median(h.quoted[recent_q]))
            drivers.append(Driver(factor="market trend", effect_weeks=round(allrec - old, 1),
                                  explanation=f"Category quotes moved from {old:.0f} to {allrec:.0f} wks (median, 6-18 months ago vs last 6 months)."))
    lvl = q.attributes.get("custom_level")
    if lvl in LEVELS:
        same = d_idx[h.level[d_idx] == lvl]
        if len(same) >= 5:
            eff = float(np.median(h.actual[same]) - np.median(h.actual[d_idx]))
            drivers.append(Driver(factor=f"spec: {lvl}", effect_weeks=round(eff, 1),
                                  explanation=f"Delivered '{lvl}' orders ran {eff:+.0f} wks vs all delivered orders in category ({len(same)} orders)."))
    size = _size(q.attributes)
    if size:
        band = d_idx[np.abs(np.log(np.nan_to_num(h.size[d_idx], nan=1e9) / size)) < 0.25]
        if len(band) >= 5:
            eff = float(np.median(h.actual[band]) - np.median(h.actual[d_idx]))
            drivers.append(Driver(factor="size/rating", effect_weeks=round(eff, 1),
                                  explanation=f"Orders of similar rating ({len(band)}) ran {eff:+.0f} wks vs category median."))

    realism = None
    if q.vendor_quoted_weeks:
        v = q.vendor_quoted_weeks
        realism = ("optimistic: quote is below P10 of what comparable orders actually took" if v < p10 else
                   "plausible but tight: quote is between P10 and P50" if v < p50 else
                   "realistic: quote is between P50 and P90" if v <= p90 else "conservative: quote is above P90")

    # ---------------- sources: the most influential rows
    top = d_idx[np.argsort(-w_slip)[:6]]
    fields = ["order_id", "vendor", "order_date", "custom_level", "ampacity_a", "kva", "kw", "quoted_weeks", "actual_weeks"]
    sources = [table.cite_row(int(i), [f for f in fields if table.rows[int(i)].get(f)]) for i in top]

    width = (p90 - p10) / max(p50, 1)
    score = 0.3 + 0.45 * min(1.0, neff_slip / 25) + 0.15 * (1 if n_v >= 5 or not q.vendor else 0) + 0.1 * (1 - min(1.0, width))
    if neff_slip < 8:
        hr.add(f"Thin evidence: effective sample size {neff_slip:.1f} delivered comparables.")
    if realism and realism.startswith("optimistic"):
        hr.add(f"Vendor quote ({q.vendor_quoted_weeks:g} wks) is below P10; plan to P50/P90 and ask the vendor to confirm a factory slot in writing.")
    return LeadTimeEstimate(
        meta=run.meta(), item_id=q.item_id, category=q.category, p10_weeks=p10, p50_weeks=p50, p90_weeks=p90,
        p10_date=start + timedelta(weeks=p10), p50_date=start + timedelta(weeks=p50), p90_date=start + timedelta(weeks=p90),
        vendor_quoted_weeks=q.vendor_quoted_weeks, quote_realism=realism, n_comparables=int(len(d_idx)),
        effective_n=round(neff_slip, 1),
        method=(f"Monte Carlo of quote x slip ratio: quote level from {quote_basis}; slip from {len(d_idx)} delivered comparable orders "
                f"weighted by spec similarity and recency" + (f", shifted to {q.vendor}'s own record ({n_v} orders)" if n_v >= 5 else "") + "."),
        drivers=drivers, sources=sources,
        confidence=conf(score, f"Effective n={neff_slip:.1f}; interval width {width:.0%} of P50; vendor-specific data {'used' if n_v >= 5 else 'not available'}."),
        human_review=hr)
