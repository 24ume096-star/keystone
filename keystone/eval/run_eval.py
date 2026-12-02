"""keystone eval — score every specialist on freshly generated cases it has never seen.

  * compliance: random specs + submittals with planted deviations/omissions
  * bid leveling: random bids with planted inclusions, exclusions (listed and buried), adders,
    prices, lead times and commercial conditions, in three different layouts
  * lead time: temporal backtest - predict each recent order using only data available on its
    order date, then compare with what it actually took
Each document task is reported for the DEV phrasing pool and the HOLDOUT pool separately.
"""
from __future__ import annotations

import json
import random
import time
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

import numpy as np

from ..agents.bid_leveling import level_bids
from ..agents.compliance import check_compliance
from ..agents.lead_time import DEFAULT_HISTORY, predict_lead_time
from ..agents.requirements import extract_requirements
from ..common import knowledge
from ..docs import load_document, load_table
from ..schemas import DocumentRef, LeadTimeQuery, ScopeItem
from .generators import bid_case, compliance_case


def _ratio(a, b):
    return round(a / b, 3) if b else None


def eval_compliance(n: int, seed: int, pool: str) -> dict:
    rng = random.Random(seed)
    c = Counter()
    conf = Counter()
    t0 = time.perf_counter()
    for _ in range(n):
        case = compliance_case(rng, pool)
        rs = extract_requirements(DocumentRef(text=case.spec, doc_id="spec"))
        rep = check_compliance(rs, DocumentRef(text=case.submittal, doc_id="submittal"))
        by_ref = defaultdict(list)
        for it in rep.items:
            by_ref[it.requirement.req_id.rsplit("-", 1)[0]].append(it)
        for ref, (param, truth) in case.truth.items():
            cands = [i for i in by_ref.get(ref, []) if i.requirement.parameter == param]
            if param == "standard":
                cands = [i for i in cands if i.requirement.values == ["UL 1558"]]
            c["total"] += 1
            c[f"truth_{truth}"] += 1
            if not cands:
                c["not_extracted"] += 1
                conf[(truth, "NOT_EXTRACTED")] += 1
                continue
            pred = cands[0].status.value
            conf[(truth, pred)] += 1
            c["extracted"] += 1
            c["correct"] += pred == truth
            if truth in ("DEVIATES", "MISSING") and pred == "COMPLIES":
                c["unsafe_pass"] += 1
            if pred == "NEEDS_REVIEW":
                c["abstain"] += 1
            if truth == "DEVIATES":
                c["dev_hit"] += pred == "DEVIATES"
            if pred == "DEVIATES":
                c["dev_pred"] += 1
                c["dev_pred_ok"] += truth == "DEVIATES"
    secs = time.perf_counter() - t0
    non_comply = c["truth_DEVIATES"] + c["truth_MISSING"]
    return {
        "cases": n, "requirements": c["total"],
        "extraction_recall": _ratio(c["extracted"], c["total"]),
        "status_accuracy_on_extracted": _ratio(c["correct"], c["extracted"]),
        "end_to_end_accuracy": _ratio(c["correct"], c["total"]),
        "deviation_recall": _ratio(c["dev_hit"], c["truth_DEVIATES"]),
        "deviation_precision": _ratio(c["dev_pred_ok"], c["dev_pred"]),
        "unsafe_pass_rate": _ratio(c["unsafe_pass"], non_comply),
        "abstain_rate": _ratio(c["abstain"], c["extracted"]),
        "ms_per_case": round(secs / n * 1000, 1),
        "confusion": {f"{t}->{p}": v for (t, p), v in sorted(conf.items())},
    }


def eval_bids(n: int, seed: int, pool: str) -> dict:
    rng = random.Random(seed)
    tax = knowledge("scope")["items"]
    from .generators import SCOPE_NAMES
    scope = [ScopeItem(scope_id=s, name=tax[s]["name"], critical=bool(tax[s].get("critical"))) for s in SCOPE_NAMES]
    c = Counter()
    conf = Counter()
    t0 = time.perf_counter()
    for k in range(n):
        case = bid_case(rng, pool)
        rep = level_bids([DocumentRef(text=case.text, doc_id=f"bid{k}")], scope_items=scope, bidder_ids=["b"])
        b = rep.bidders[0]
        cells = {line.scope.scope_id: line.cells["b"] for line in rep.matrix}
        for sid, (truth, hidden) in case.truth.items():
            cell = cells[sid]
            pred = cell.status.value
            fam = "INCLUDED" if pred in ("INCLUDED", "QUALIFIED") else pred
            conf[(truth, fam)] += 1
            c["cells"] += 1
            c["cell_ok"] += fam == truth
            if truth == "EXCLUDED":
                c["excl"] += 1
                c["excl_hit"] += fam == "EXCLUDED"
                if hidden:
                    c["hidden"] += 1
                    c["hidden_hit"] += fam == "EXCLUDED" and cell.hidden
            if fam == "EXCLUDED":
                c["excl_pred"] += 1
                c["excl_pred_ok"] += truth == "EXCLUDED"
            if truth == "INCLUDED" and fam == "EXCLUDED":
                c["false_exclusion"] += 1
            if truth == "EXCLUDED" and fam == "INCLUDED":
                c["missed_exclusion_marked_included"] += 1
                if cell.confidence >= 0.6:
                    c["confident_miss"] += 1
            if sid in case.adder_prices:
                c["adders"] += 1
                c["adder_price_ok"] += cell.price == case.adder_prices[sid]
        c["base_ok"] += b.base_price == case.base
        c["lead_ok"] += b.quoted_lead_time_weeks == (float(case.lead[0]), float(case.lead[1]))
        found = {x.category.value for x in b.conditions}
        for cond in ("validity", "escalation", "tariff", "payment"):
            if cond in case.conditions:
                c["cond"] += 1
                c["cond_hit"] += cond in found
            elif cond in found:
                c["cond_false"] += 1
    secs = time.perf_counter() - t0
    return {
        "bids": n, "scope_cells": c["cells"],
        "cell_accuracy": _ratio(c["cell_ok"], c["cells"]),
        "exclusion_recall": _ratio(c["excl_hit"], c["excl"]),
        "exclusion_precision": _ratio(c["excl_pred_ok"], c["excl_pred"]),
        "hidden_exclusion_recall": _ratio(c["hidden_hit"], c["hidden"]),
        "exclusion_marked_included_rate": _ratio(c["missed_exclusion_marked_included"], c["excl"]),
        "unflagged_missed_exclusion_rate": _ratio(c["confident_miss"], c["excl"]),
        "adder_price_accuracy": _ratio(c["adder_price_ok"], c["adders"]),
        "base_price_accuracy": _ratio(c["base_ok"], n),
        "lead_time_accuracy": _ratio(c["lead_ok"], n),
        "condition_recall": _ratio(c["cond_hit"], c["cond"]),
        "false_conditions_per_bid": round(c["cond_false"] / n, 3),
        "ms_per_bid": round(secs / n * 1000, 1),
        "confusion": {f"{t}->{p}": v for (t, p), v in sorted(conf.items())},
    }


def eval_lead_time(max_orders: int = 150, test_from: date = date(2025, 7, 1), seed: int = 5) -> dict:
    table = load_table(DEFAULT_HISTORY)
    rows = [(i, r) for i, r in enumerate(table.rows) if r.get("actual_weeks") and date.fromisoformat(r["order_date"]) >= test_from]
    random.Random(seed).shuffle(rows)
    rows = rows[:max_orders]
    cover, ae, ae_quote, ae_med, width, n = 0, [], [], [], [], 0
    by_cat = defaultdict(lambda: [0, 0])
    t0 = time.perf_counter()
    for i, r in rows:
        od = date.fromisoformat(r["order_date"])
        attrs = {k: (float(r[k]) if k != "custom_level" else r[k]) for k in ("ampacity_a", "kva", "kw", "custom_level") if r.get(k)}
        e = predict_lead_time(LeadTimeQuery(item_id=r["order_id"], category=r["category"], attributes=attrs, vendor=r["vendor"],
                                            vendor_quoted_weeks=float(r["quoted_weeks"]), order_date=od), history=table, as_of=od)
        if e.p50_weeks <= 0:
            continue
        actual = float(r["actual_weeks"])
        n += 1
        hit = e.p10_weeks <= actual <= e.p90_weeks
        cover += hit
        by_cat[r["category"]][0] += hit
        by_cat[r["category"]][1] += 1
        ae.append(abs(e.p50_weeks - actual))
        ae_quote.append(abs(float(r["quoted_weeks"]) - actual))
        prior = [float(x["actual_weeks"]) for x in table.rows if x["category"] == r["category"] and x.get("actual_weeks")
                 and date.fromisoformat(x["order_date"]) + timedelta(weeks=float(x["actual_weeks"])) <= od]
        if prior:
            ae_med.append(abs(float(np.median(prior)) - actual))
        width.append(e.p90_weeks - e.p10_weeks)
    secs = time.perf_counter() - t0
    return {
        "orders_backtested": n, "test_window": f"orders placed on/after {test_from.isoformat()}, predicted with data available at order date",
        "p10_p90_coverage": _ratio(cover, n), "target_coverage": 0.8,
        "p50_mae_weeks": round(float(np.mean(ae)), 2),
        "baseline_vendor_quote_mae_weeks": round(float(np.mean(ae_quote)), 2),
        "baseline_category_median_mae_weeks": round(float(np.mean(ae_med)), 2) if ae_med else None,
        "mean_interval_width_weeks": round(float(np.mean(width)), 1),
        "coverage_by_category": {k: _ratio(v[0], v[1]) for k, v in by_cat.items()},
        "ms_per_prediction": round(secs / max(n, 1) * 1000, 1),
        "note": "History is synthetic (see DATA.md); replace with your own PO history to measure on real data.",
    }


def main(cases: int = 150, seed: int = 2026, out: str = "eval_results.json") -> dict:
    res = {"seed": seed, "generated_on": date.today().isoformat()}
    for pool in ("DEV", "HOLDOUT"):
        res[f"compliance_{pool.lower()}"] = eval_compliance(cases, seed, pool)
        res[f"bid_leveling_{pool.lower()}"] = eval_bids(cases, seed + 1, pool)
    res["lead_time_backtest"] = eval_lead_time()
    Path(out).write_text(json.dumps(res, indent=2))
    _print(res)
    print(f"\nfull results -> {out}")
    return res


def _print(res: dict) -> None:
    def row(name, d, keys):
        print(f"\n{name}")
        for k in keys:
            print(f"  {k:<34} {d.get(k)}")
    for pool in ("dev", "holdout"):
        row(f"SPEC COMPLIANCE ({pool.upper()} phrasing, {res[f'compliance_{pool}']['cases']} cases, {res[f'compliance_{pool}']['requirements']} requirements)",
            res[f"compliance_{pool}"], ["extraction_recall", "status_accuracy_on_extracted", "end_to_end_accuracy", "deviation_recall",
                                        "deviation_precision", "unsafe_pass_rate", "abstain_rate", "ms_per_case"])
        row(f"BID LEVELING ({pool.upper()} phrasing, {res[f'bid_leveling_{pool}']['bids']} bids, {res[f'bid_leveling_{pool}']['scope_cells']} scope cells)",
            res[f"bid_leveling_{pool}"], ["cell_accuracy", "exclusion_recall", "exclusion_precision", "hidden_exclusion_recall",
                                          "exclusion_marked_included_rate", "unflagged_missed_exclusion_rate", "adder_price_accuracy", "base_price_accuracy",
                                          "lead_time_accuracy", "condition_recall", "false_conditions_per_bid", "ms_per_bid"])
    row("LEAD TIME (temporal backtest)", res["lead_time_backtest"],
        ["orders_backtested", "p10_p90_coverage", "p50_mae_weeks", "baseline_vendor_quote_mae_weeks",
         "baseline_category_median_mae_weeks", "mean_interval_width_weeks", "ms_per_prediction"])


if __name__ == "__main__":
    main()
