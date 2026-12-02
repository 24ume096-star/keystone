"""keystone command line. Every specialist is one subcommand; output is JSON on stdout."""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from . import service

from .common import repo_root

ROOT = repo_root()
SAMPLE = ROOT / "data" / "sample" / "project_alpha" / "project.yaml"


def _print(obj) -> None:
    if hasattr(obj, "model_dump"):
        obj = obj.model_dump(mode="json")
    json.dump(obj, sys.stdout, indent=2, default=str)
    sys.stdout.write("\n")


def cmd_demo(a) -> None:
    from .agents.package import review_package
    from .report import render

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    r = review_package(a.project or SAMPLE, simulations=a.simulations)
    secs = time.perf_counter() - t0
    (out / "package_review.json").write_text(r.model_dump_json(indent=2))
    (out / "package_review.html").write_text(render(r), encoding="utf-8")
    p = print
    p(f"\nKEYSTONE package review: {r.package}   ({secs:.2f}s, no model calls)\n")
    p(f"{'bidder':<12}{'eligible':<10}{'leveled':>13}{'submittal':>22}{'LT P50/P90 wk':>16}{'exp.delay':>11}{'risk-adj cost':>16}")
    for o in sorted(r.outlook, key=lambda o: (not o.eligible, o.risk_adjusted_cost or 9e18)):
        p(f"{o.bidder_id:<12}{str(o.eligible):<10}{(o.leveled_price or 0):>13,.0f}{(o.compliance_action.value if o.compliance_action else '-'):>22}"
          f"{f'{o.lead_time_p50_weeks}/{o.lead_time_p90_weeks}':>16}{(o.expected_delay_days or 0):>9.0f} d{(o.risk_adjusted_cost or 0):>16,.0f}")
    p("\nCROSS-CHECKS")
    for x in r.cross_checks:
        p(f"  [{x.severity}] {x.finding}")
    p(f"\nDECISION: {r.decision.action}")
    for w in r.decision.why:
        p(f"  - {w}")
    for b in r.decision.blockers:
        p(f"  ! {b}")
    p(f"\nwrote {out / 'package_review.json'}\nwrote {out / 'package_review.html'}  (open in a browser)\n")


def cmd_schemas(a) -> None:
    from .schemas import ALL_MODELS

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, m in ALL_MODELS.items():
        (out / f"{name}.schema.json").write_text(json.dumps(m.model_json_schema(), indent=2))
    print(f"wrote {len(ALL_MODELS)} schemas to {out}")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="keystone", description="Specialist procurement agents for construction.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("demo", help="Run the full package review on the sample project and write an HTML brief")
    s.add_argument("--project", help="project.yaml (default: sample Project Alpha)")
    s.add_argument("--out", default="out")
    s.add_argument("--simulations", type=int, default=1500)
    s.set_defaults(fn=cmd_demo)

    s = sub.add_parser("requirements", help="Extract structured requirements from a spec")
    s.add_argument("spec")
    s.set_defaults(fn=lambda a: _print(service.extract_requirements(a.spec)))

    s = sub.add_parser("compliance", help="Check a submittal against a spec")
    s.add_argument("spec"); s.add_argument("submittal")
    s.set_defaults(fn=lambda a: _print(service.check_compliance(a.spec, a.submittal)))

    s = sub.add_parser("level", help="Level bids")
    s.add_argument("bids", nargs="+"); s.add_argument("--spec"); s.add_argument("--ids", help="comma-separated bidder ids")
    s.set_defaults(fn=lambda a: _print(service.level_bids(a.bids, a.spec, a.ids.split(",") if a.ids else None)))

    s = sub.add_parser("lead-time", help="Predict a lead-time range")
    s.add_argument("--category", required=True); s.add_argument("--vendor"); s.add_argument("--quote", type=float)
    s.add_argument("--order-date"); s.add_argument("--as-of"); s.add_argument("--history")
    s.add_argument("--attr", action="append", default=[], help="key=value, e.g. ampacity_a=5000 custom_level=engineered")
    s.set_defaults(fn=lambda a: _print(service.predict_lead_time(
        a.category, {k: (float(v) if v.replace('.', '', 1).isdigit() else v) for k, v in (x.split("=", 1) for x in a.attr)},
        a.vendor, a.quote, a.order_date, a.history, a.as_of)))

    s = sub.add_parser("schedule", help="Schedule & delivery risk")
    s.add_argument("schedule"); s.add_argument("po_register"); s.add_argument("--data-date", required=True)
    s.add_argument("--target"); s.add_argument("--history"); s.add_argument("--simulations", type=int, default=2000)
    s.set_defaults(fn=lambda a: _print(service.assess_schedule_risk(a.schedule, a.po_register, a.data_date, a.target, a.history, a.simulations)))

    s = sub.add_parser("substitutes", help="Check alternate products for equivalence")
    s.add_argument("spec"); s.add_argument("candidates", nargs="+")
    s.set_defaults(fn=lambda a: _print(service.check_substitutes(a.spec, a.candidates)))

    s = sub.add_parser("package", help="Full package review from a project.yaml")
    s.add_argument("project"); s.add_argument("--report", help="write HTML brief here")
    s.set_defaults(fn=lambda a: _print(service.review_package(a.project, a.report)))

    s = sub.add_parser("eval", help="Score the specialists on freshly generated, unseen cases")
    s.add_argument("--cases", type=int, default=150); s.add_argument("--seed", type=int, default=2026)
    s.add_argument("--out", default="eval_results.json")
    s.set_defaults(fn=lambda a: __import__("keystone.eval.run_eval", fromlist=["main"]).main(a.cases, a.seed, a.out))

    s = sub.add_parser("mcp", help="Serve all specialists over MCP (stdio by default)")
    s.add_argument("--http", action="store_true"); s.add_argument("--port", type=int, default=8765)
    s.add_argument("--host", default="127.0.0.1")
    s.set_defaults(fn=lambda a: __import__("keystone.mcp_server", fromlist=["main"]).main(a.http, a.port, a.host))

    s = sub.add_parser("api", help="Serve the HTTP API")
    s.add_argument("--port", type=int, default=8000); s.add_argument("--host", default="127.0.0.1")
    s.set_defaults(fn=lambda a: __import__("uvicorn").run("keystone.api:app", host=a.host, port=a.port))

    s = sub.add_parser("schemas", help="Export JSON Schemas of the shared data contracts")
    s.add_argument("--out", default=str(ROOT / "schemas"))
    s.set_defaults(fn=cmd_schemas)

    a = ap.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
