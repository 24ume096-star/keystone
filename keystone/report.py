"""Render a PackageReview as one self-contained HTML brief a procurement manager can open,
print or forward. Every number links back to its source via hover citations."""
from __future__ import annotations

import html
from datetime import datetime

from .schemas import Citation, PackageReview

CSS = """
:root{--ink:#1d2327;--muted:#5f6b73;--line:#e3e7ea;--bg:#f6f7f8;--card:#fff;--ok:#1f7a4d;--okbg:#e6f4ec;--warn:#a15c00;--warnbg:#fff3e0;
--bad:#b3261e;--badbg:#fdecea;--info:#245b9e;--infobg:#e8f0fb;--accent:#c2410c}
*{box-sizing:border-box}body{margin:0;font:14px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Inter,Roboto,Arial,sans-serif;color:var(--ink);background:var(--bg)}
.wrap{max-width:1180px;margin:0 auto;padding:28px 22px 60px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:16px;margin:30px 0 10px;padding-bottom:6px;border-bottom:1px solid var(--line)}
h3{font-size:14px;margin:16px 0 6px}.muted{color:var(--muted)}.small{font-size:12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px 18px;margin:10px 0}
.decision{border-left:5px solid var(--accent)}.decision .big{font-size:19px;font-weight:650;margin:2px 0 8px}
table{border-collapse:collapse;width:100%;background:var(--card);font-size:13px}th,td{border:1px solid var(--line);padding:6px 8px;text-align:left;vertical-align:top}
th{background:#fafbfc;font-weight:600}td.num{text-align:right;font-variant-numeric:tabular-nums}
.pill{display:inline-block;padding:1px 8px;border-radius:999px;font-size:11.5px;font-weight:600}
.INCLUDED,.COMPLIES,.APPROVED,.EQUIVALENT{background:var(--okbg);color:var(--ok)}
.EXCLUDED,.DEVIATES,.REJECTED,.NOT_EQUIVALENT,.blocker{background:var(--badbg);color:var(--bad)}
.QUALIFIED,.NEEDS_REVIEW,.APPROVED_AS_NOTED,.REVISE_AND_RESUBMIT,.warning{background:var(--warnbg);color:var(--warn)}
.SILENT,.MISSING,.info,.low{background:#eef0f2;color:#4a555c}.high{background:var(--badbg);color:var(--bad)}.medium{background:var(--warnbg);color:var(--warn)}
.cite{border-bottom:1px dotted var(--info);color:var(--info);cursor:help;font-size:11.5px;white-space:nowrap}
.hidden-tag{background:var(--bad);color:#fff;border-radius:4px;padding:0 5px;font-size:10.5px;margin-left:4px}
.bar{position:relative;height:18px;background:#eef0f2;border-radius:4px;margin:4px 0}
.bar .rng{position:absolute;top:3px;height:12px;background:#9cc3ea;border-radius:3px}.bar .p50{position:absolute;top:0;width:2px;height:18px;background:var(--info)}
.bar .q{position:absolute;top:-2px;width:0;height:22px;border-left:2px dashed var(--accent)}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:12px}
ul{margin:6px 0 6px 18px;padding:0}li{margin:2px 0}details summary{cursor:pointer;color:var(--info)}
.kpi{display:flex;gap:22px;flex-wrap:wrap}.kpi div{min-width:140px}.kpi b{display:block;font-size:18px}
"""


def e(x) -> str:
    return html.escape("" if x is None else str(x))


def cite(c: Citation | None) -> str:
    if c is None:
        return ""
    loc = c.locator or (f"p.{c.page} L{c.line_start}" if c.page else "")
    label = f"{c.doc_id} · {loc}" if loc else c.doc_id
    q = c.quote if len(c.quote) < 400 else c.quote[:400] + "…"
    href = f' onclick="window.open(\'{e(c.url)}\')"' if c.url else ""
    return f'<span class="cite" title="{e(q)}"{href}>{e(label)}</span>'


def money(v) -> str:
    return "—" if v is None else f"${v:,.0f}"


def pill(v) -> str:
    v = getattr(v, "value", v)
    return f'<span class="pill {e(v)}">{e(str(v).replace("_", " "))}</span>' if v else "—"


def render(r: PackageReview) -> str:
    lev = r.bid_leveling
    bidders = [b.bidder_id for b in lev.bidders]
    out = [f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
           f"<title>Package review — {e(r.package)}</title><style>{CSS}</style></head><body><div class='wrap'>"]
    out.append(f"<div class='muted small'>Keystone package review · generated {datetime.now():%Y-%m-%d %H:%M} · run {e(r.meta.run_id)} · {r.meta.duration_ms} ms · models: "
               f"{e(', '.join(m.name for m in r.meta.models) or 'none (deterministic core)')}</div>")
    out.append(f"<h1>{e(r.package)}</h1>")
    d = r.decision
    out.append("<div class='card decision'>")
    out.append(f"<div class='muted small'>RECOMMENDATION · confidence {r.confidence.score:.2f} · requires human approval</div>")
    out.append(f"<div class='big'>{e(d.action)}</div><ul>" + "".join(f"<li>{e(w)}</li>" for w in d.why) + "</ul>")
    if d.blockers:
        out.append("<h3>Clear before issuing the PO</h3><ul>" + "".join(f"<li>{e(b)}</li>" for b in d.blockers) + "</ul>")
    out.append("</div>")

    # outlook
    out.append("<h2>Bidders side by side</h2><table><tr><th>Bidder</th><th>Eligible</th><th>Leveled price</th><th>Submittal</th>"
               "<th>Lead time P50 / P90</th><th>Finish P80</th><th>Expected delay</th><th>Delay cost</th><th>Risk-adjusted cost</th></tr>")
    for o in sorted(r.outlook, key=lambda o: (not o.eligible, o.risk_adjusted_cost or 9e18)):
        out.append(f"<tr><td><b>{e(o.bidder_id)}</b><div class='small muted'>{e(o.vendor_name)}</div></td><td>{'yes' if o.eligible else pill('REJECTED')}</td>"
                   f"<td class='num'>{money(o.leveled_price)}{' +gaps' if o.unpriced_gaps else ''}</td><td>{pill(o.compliance_action)}</td>"
                   f"<td class='num'>{e(o.lead_time_p50_weeks)} / {e(o.lead_time_p90_weeks)} wks</td><td>{e(o.finish_p80)}</td>"
                   f"<td class='num'>{'' if o.expected_delay_days is None else f'{o.expected_delay_days:.0f} d'}</td><td class='num'>{money(o.delay_cost)}</td>"
                   f"<td class='num'><b>{money(o.risk_adjusted_cost)}</b></td></tr>")
    out.append("</table>")

    if r.cross_checks:
        out.append("<h2>Cross-checks between specialists</h2>")
        for x in r.cross_checks:
            out.append(f"<div class='card'>{pill(x.severity)} <b>{e(x.kind.replace('_', ' '))}</b> <span class='muted small'>({e(' + '.join(x.agents))})</span>"
                       f"<div>{e(x.finding)}</div><div>{' '.join(cite(c) for c in x.citations)}</div></div>")

    # bid matrix
    out.append(f"<h2>Bid leveling matrix</h2><div class='muted small'>Hover any cell reference to see the exact bid text. "
               f"<span class='hidden-tag'>hidden</span> = exclusion buried outside the bid's Exclusions section.</div>")
    out.append("<table><tr><th>Scope (from spec)</th>" + "".join(f"<th>{e(b)}</th>" for b in bidders) + "</tr>")
    for line in lev.matrix:
        sc = line.scope
        out.append(f"<tr><td>{e(sc.name)}{' <b>*</b>' if sc.critical else ''}<div>{cite(sc.citation)}</div></td>")
        for b in bidders:
            c = line.cells[b]
            extra = (f" <span class='small'>{money(c.price)}{' adder' if c.optional_adder else ''}</span>" if c.price else "")
            out.append(f"<td>{pill(c.status)}{'<span class=hidden-tag>hidden</span>' if c.hidden else ''}{extra}"
                       f"<div>{' '.join(cite(x) for x in c.citations[:2])}</div></td>")
        out.append("</tr>")
    out.append("<tr><th>Base price</th>" + "".join(f"<td class='num'>{money(s.base_price)} {cite(s.base_price_citation)}</td>" for s in lev.bidders) + "</tr>")
    out.append("<tr><th>Plugs to cover gaps</th>" + "".join(
        "<td class='small'>" + "<br>".join(f"{e(p.scope_id)}: {money(p.amount) if p.amount else '<b>unpriced</b>'} <span class='muted'>({e(p.basis)})</span>" for p in s.plugs) + "</td>"
        for s in lev.bidders) + "</tr>")
    out.append("<tr><th>Leveled price</th>" + "".join(f"<td class='num'><b>{money(s.leveled_price)}</b>{' (lower bound)' if s.unpriced_gaps else ''}</td>" for s in lev.bidders) + "</tr>")
    out.append("<tr><th>Quoted lead time</th>" + "".join(f"<td>{e('%g-%g wks' % s.quoted_lead_time_weeks) if s.quoted_lead_time_weeks else '—'} {cite(s.lead_time_citation)}</td>" for s in lev.bidders) + "</tr>")
    out.append("<tr><th>Commercial conditions</th>" + "".join(
        "<td class='small'>" + "<br>".join(f"{pill(c.severity)} {e(c.category.value)}: {e(c.why)} {cite(c.citation)}" for c in s.conditions + s.declared_deviations) + "</td>"
        for s in lev.bidders) + "</tr></table>")

    # compliance
    out.append("<h2>Spec compliance by submittal</h2><div>")
    for b, cr in r.compliance.items():
        bad = [i for i in cr.items if i.status.value != "COMPLIES"]
        counts = ", ".join(k.lower().replace("_", " ") + f" {v}" for k, v in cr.counts.items())
        out.append(f"<div class='card'><b>{e(b)}</b> · {pill(cr.recommended_action)} <span class='muted small'>{e(counts)}</span>")
        if bad:
            out.append("<table><tr><th>Req</th><th>Status</th><th>Finding</th></tr>")
            for i in bad:
                out.append(f"<tr><td>{e(i.requirement.req_id)}{' *' if i.requirement.critical else ''}<div>{cite(i.requirement.citation)}</div></td><td>{pill(i.status)}</td>"
                           f"<td>{e(i.explanation)}<div>{' '.join(cite(c) for c in i.evidence[:2])}</div></td></tr>")
            out.append("</table>")
        else:
            out.append("<div class='muted'>Every extracted requirement complies.</div>")
        out.append(f"<details><summary>All {len(cr.items)} checks</summary><table>" + "".join(
            f"<tr><td>{e(i.requirement.req_id)}</td><td>{pill(i.status)}</td><td class='small'>{e(i.explanation)} {' '.join(cite(c) for c in i.evidence[:1])}</td></tr>" for i in cr.items)
            + "</table></details></div>")
    out.append("</div>")

    # lead time
    if r.lead_times:
        lo = min(x.p10_weeks for x in r.lead_times.values()) - 8
        hi = max(x.p90_weeks for x in r.lead_times.values()) + 8
        span = max(hi - lo, 1)
        pos = lambda v: f"{(v - lo) / span * 100:.1f}%"
        out.append(f"<h2>Lead time: quote vs what history says</h2><div class='muted small'>Blue = P10–P90 range, dark tick = P50, dashed = vendor quote. Axis {lo:.0f}–{hi:.0f} weeks.</div><div class='grid'>")
        for b, x in r.lead_times.items():
            q = f"<div class='q' style='left:{pos(x.vendor_quoted_weeks)}'></div>" if x.vendor_quoted_weeks else ""
            out.append(f"<div class='card'><b>{e(b)}</b> <span class='muted small'>{e(x.quote_realism)}</span>"
                       f"<div class='bar'><div class='rng' style='left:{pos(x.p10_weeks)};width:{(x.p90_weeks - x.p10_weeks) / span * 100:.1f}%'></div>"
                       f"<div class='p50' style='left:{pos(x.p50_weeks)}'></div>{q}</div>"
                       f"<div class='small'>P10/P50/P90 <b>{x.p10_weeks:g} / {x.p50_weeks:g} / {x.p90_weeks:g} wks</b> → P50 delivery {e(x.p50_date)} · effective n {x.effective_n:g} · confidence {x.confidence.score:.2f}</div>"
                       "<ul class='small'>" + "".join(f"<li><b>{e(dv.factor)}</b> ({dv.effect_weeks:+g} wks): {e(dv.explanation)}</li>" for dv in x.drivers) + "</ul>"
                       f"<div class='small muted'>{e(x.method)}</div><div>{' '.join(cite(c) for c in x.sources[:4])}</div></div>")
        out.append("</div>")

    # schedule
    rec = d.recommended_bidder
    sr = r.schedule.get(rec) if rec else None
    if sr:
        out.append(f"<h2>Schedule risk if {e(rec)} is awarded</h2><div class='card kpi'>"
                   f"<div><span class='muted small'>Target finish</span><b>{e(sr.target_finish)}</b></div>"
                   f"<div><span class='muted small'>Finish P50 / P80</span><b>{e(sr.finish_p50)} / {e(sr.finish_p80)}</b></div>"
                   f"<div><span class='muted small'>P(meet target)</span><b>{(sr.prob_meet_target or 0):.0%}</b></div>"
                   f"<div><span class='muted small'>Expected lateness</span><b>{e(sr.expected_lateness_days)} days</b></div>"
                   f"<div><span class='muted small'>Simulations</span><b>{sr.simulations:,}</b></div></div>")
        out.append("<table><tr><th>#</th><th>Item</th><th>Needed on site</th><th>Forecast P50 / P90</th><th>Slip P50 / P90</th><th>Drives finish</th><th>Exp. delay</th><th>Warning signs</th><th>Next actions</th></tr>")
        for it in sr.items:
            out.append(f"<tr><td>{it.rank}</td><td><b>{e(it.item_id)}</b><div class='small'>{e(it.description)}</div><div class='small muted'>{e(it.vendor)} · gates {e(it.gating_activity)}</div></td>"
                       f"<td>{e(it.required_on_site)}</td><td>{e(it.forecast_p50)}<br>{e(it.forecast_p90)}</td>"
                       f"<td class='num'>{it.slip_days_p50:+d} d<br>{it.slip_days_p90:+d} d</td><td class='num'>{it.criticality_index:.0%}</td><td class='num'>{it.expected_delay_days:.0f} d</td>"
                       "<td class='small'><ul>" + "".join(f"<li>{e(s.detail)} {cite(s.citation)}</li>" for s in it.warning_signs) + "</ul></td>"
                       "<td class='small'><ul>" + "".join(f"<li><b>{e(a.urgency.replace('_', ' '))}</b>: {e(a.action)}</li>" for a in it.actions) + "</ul></td></tr>")
        out.append(f"</table><div class='small muted'>Critical path at P50 deliveries: {e(' → '.join(sr.critical_path))}</div>")

    # human review + trace
    out.append("<h2>Why a person must look</h2><ul>" + "".join(f"<li>{e(x)}</li>" for x in r.human_review.reasons) + "</ul>")
    out.append("<h2>Trace</h2><table><tr><th>#</th><th>Specialist</th><th>Purpose</th><th>Result</th><th>ms</th></tr>" + "".join(
        f"<tr><td>{t.step}</td><td>{e(t.agent)}</td><td>{e(t.purpose)}</td><td class='small'>{e(t.output_summary)}</td><td class='num'>{t.duration_ms}</td></tr>" for t in r.trace) + "</table>")
    out.append("<p class='small muted'>Sample project data is fictional and authored for demonstration. Every finding above is traceable to the cited document line or data row.</p>")
    out.append("</div></body></html>")
    return "".join(out)
