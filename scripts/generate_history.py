"""Generate the SYNTHETIC equipment order history used by the lead-time specialist.

Why synthetic: real purchase-order histories are confidential client data, which the
hackathon rules forbid. Instead we simulate an order book whose *market levels* are
calibrated to public 2025-2026 lead-time ranges (data/market/lead_time_anchors.yaml) and
whose vendors (all fictional) have different quoting habits and delivery reliability.

The model never sees these parameters. It only sees the CSV, exactly as it would see a
real contractor's PO history, and must recover vendor slip, market trend and spec effects
from the rows. Swap in your own history.csv with the same columns to use real data.

    python scripts/generate_history.py  ->  data/sample/lead_time_history.csv
"""
from __future__ import annotations

import csv
import math
import random
from datetime import date, timedelta
from pathlib import Path

SEED = 20261202
DATA_DATE = date(2026, 12, 1)
OUT = Path(__file__).resolve().parents[1] / "data" / "sample" / "lead_time_history.csv"

# market level (weeks, true order-to-delivery, mid spec) at three points in time
MARKET = {
    "lv_switchgear": [(date(2023, 1, 1), 42), (date(2024, 7, 1), 50), (date(2026, 10, 1), 58)],
    "mv_switchgear": [(date(2023, 1, 1), 50), (date(2024, 7, 1), 60), (date(2026, 10, 1), 66)],
    "pad_transformer": [(date(2023, 1, 1), 64), (date(2024, 7, 1), 56), (date(2026, 10, 1), 50)],
    "generator": [(date(2023, 1, 1), 60), (date(2024, 7, 1), 66), (date(2026, 10, 1), 70)],
    "ups": [(date(2023, 1, 1), 36), (date(2024, 7, 1), 40), (date(2026, 10, 1), 44)],
}
# vendor: (speed offset weeks, slip mean = actual/quoted, slip sd)
VENDORS = {
    "lv_switchgear": {"Apex Power Systems": (-3, 1.04, 0.04), "Brightline Electrical Supply": (-10, 1.36, 0.12),
                      "Cobalt Switchgear Co.": (6, 1.12, 0.06), "Delta Ridge Electric": (0, 1.18, 0.09),
                      "Ironwood Controls": (1, 1.08, 0.07)},
    "mv_switchgear": {"Delta Ridge Electric": (0, 1.15, 0.08), "Ironwood Controls": (2, 1.07, 0.06)},
    "pad_transformer": {"Northgate Transformer": (0, 1.06, 0.05), "Kestrel Magnetics": (3, 1.20, 0.10)},
    "generator": {"Meridian Power Gen": (4, 1.22, 0.09), "Summit Engine Works": (0, 1.10, 0.06)},
    "ups": {"Vantage Critical Power": (0, 1.08, 0.05), "Halcyon UPS Systems": (2, 1.15, 0.09)},
}
COUNTS = {"lv_switchgear": 300, "mv_switchgear": 90, "pad_transformer": 120, "generator": 110, "ups": 120}


def market(cat: str, d: date) -> float:
    pts = MARKET[cat]
    if d <= pts[0][0]:
        return pts[0][1]
    for (d0, v0), (d1, v1) in zip(pts, pts[1:]):
        if d <= d1:
            f = (d - d0).days / (d1 - d0).days
            return v0 + f * (v1 - v0)
    return pts[-1][1]


def main() -> None:
    rng = random.Random(SEED)
    rows = []
    n = 0
    for cat, count in COUNTS.items():
        vendors = list(VENDORS[cat].items())
        for _ in range(count):
            n += 1
            od = date(2023, 1, 1) + timedelta(days=rng.randint(0, (date(2026, 11, 15) - date(2023, 1, 1)).days))
            amp = kva = kw = ""
            level = rng.choices(["standard", "configured", "engineered"], [0.3, 0.45, 0.25])[0]
            spec_eff = {"standard": -9, "configured": 0, "engineered": 7}[level]
            if cat in ("lv_switchgear", "mv_switchgear"):
                amp = rng.choice([1600, 2000, 3000, 4000, 5000] if cat == "lv_switchgear" else [1200, 2000, 3000])
                spec_eff += 2.5 * math.log2(amp / 3000)
            elif cat in ("pad_transformer", "ups"):
                kva = rng.choice([1000, 1500, 2000, 2500, 3000] if cat == "pad_transformer" else [500, 750, 1000, 1250, 1500])
                spec_eff += 3 * math.log2(kva / (2000 if cat == "pad_transformer" else 1000))
                if cat == "ups":
                    level = rng.choice(["standard", "configured"])
            else:
                kw = rng.choice([1500, 2000, 2500, 3000])
                spec_eff += 4 * math.log2(kw / 2000)
            vname, (speed, slip_mu, slip_sd) = rng.choice(vendors)
            actual = max(8.0, market(cat, od) + spec_eff + speed + rng.gauss(0, 3.0))
            slip = max(0.9, rng.gauss(slip_mu, slip_sd))
            quoted = round(actual / slip)
            delivered = od + timedelta(weeks=actual)
            done = delivered <= DATA_DATE
            rows.append({
                "order_id": f"H-{n:04d}", "category": cat, "vendor": vname, "order_date": od.isoformat(),
                "ampacity_a": amp, "kva": kva, "kw": kw, "custom_level": level,
                "quoted_weeks": quoted, "actual_weeks": round(actual, 1) if done else "",
                "status": "delivered" if done else "open",
                "source": "synthetic v1 (calibrated to public 2025-26 ranges, see DATA.md)",
            })
    rows.sort(key=lambda r: (r["category"], r["order_date"]))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {len(rows)} rows -> {OUT}")


if __name__ == "__main__":
    main()
