"""Specialist 2 — Bid leveling.

Lines up bids for the same package on a common scope baseline (from the spec when given),
classifies every scope item per bidder as INCLUDED / EXCLUDED / QUALIFIED / SILENT with
citations, catches exclusions buried outside the 'Exclusions' section ("hidden"), extracts
commercial conditions (validity, escalation, tariffs, payment, liability, lead time), prices
gaps with defensible plugs (the bidder's own optional adder, else the median of what the
other bidders itemized for the same scope — never an invented number), and recommends an
award with reasons an estimator can check.
"""
from __future__ import annotations

import re
import statistics
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from ..common import Run, conf, knowledge, verify_citation
from ..docs import Document, Line, is_furniture, load_document, norm
from ..llm import LLM
from ..schemas import (AwardRecommendation, BidLevelingReport, BidSummary, Citation, ComplianceReport,
                       Condition, ConditionCategory, DocumentRef, HumanReview, Plug, RequirementSet,
                       ScopeCell, ScopeItem, ScopeLine, ScopeStatus, SubmittalAction)
from ..units import clean_leaders, parse_money

ST = ScopeStatus
CC = ConditionCategory

HEADINGS = [
    ("exclusions", re.compile(r"^(?:scope\s+)?(?:exclusions?|excluded items?|items? not included|not included|the following (?:items )?are (?:excluded|not included))\b", re.I)),
    ("deviations", re.compile(r"^(?:deviations?|exceptions?(?: to (?:the )?spec(?:ification)?s?)?|technical exceptions|alternates?)\b", re.I)),
    ("inclusions", re.compile(r"^(?:inclusions?|scope of supply|scope of work|our scope|included|(?:the )?(?:base )?(?:bid|price|quotation|proposal) includes?)\b", re.I)),
    ("pricing", re.compile(r"^(?:pricing(?: summary)?|price summary|price breakdown|bid form|schedule of values)\b", re.I)),
    ("clarifications", re.compile(r"^(?:clarifications?|qualifications?|assumptions?|scope notes|notes|general notes|conditions)\b", re.I)),
    ("commercial", re.compile(r"^(?:commercial(?: terms)?|terms(?: and conditions)?|payment|delivery|lead time|schedule)\b", re.I)),
]
BULLET = re.compile(r"^\s*(?:[-•*▪]|\d{1,2}[.)]|[a-z][.)]|item\s+\d+)\s*", re.I)
OPT_BULLET = re.compile(r"^\s*(?:optional\s+)?(?:adder|alternate|option)\s+[A-Z]?\d+\b", re.I)
DELIM = re.compile(r",(?!\d{3})|;|\.\s")

EXCL = re.compile(r"\b(excluded|excludes?|not included|not part of|not provided|is not provided|are not provided|no allowance|by others|"
                  r"by the (?:purchaser|buyer|owner|customer|contractor|gc)|responsibility of (?:the )?(?:purchaser|buyer|owner|customer|contractor|others)|"
                  r"to be (?:provided|furnished) by (?:others|the owner|the purchaser|the buyer)|n\.?i\.?c\.?|not in contract|"
                  r"(?:we )?(?:have|did|do|does) not (?:include|included|provide|quote)|separate (?:field service )?(?:agreement|contract|purchase order|po)|"
                  r"freight collect|fob factory|fob shipping point|fob origin|ex[- ]?works|exw)\b", re.I)
INCL = re.compile(r"\b(included|includes|including|include|is provided|are provided|will provide|we provide|furnished|incl\.?|"
                  r"fob jobsite|fob job site|fob destination|freight (?:prepaid|allowed)|full freight allowed)\b", re.I)
OPTIONAL = re.compile(r"\b(optional|option|adder|add of|add for|for an add|can be (?:furnished|provided|arranged|supplied|quoted|added)|"
                      r"available (?:for|at|as)|upon request|if required)\b", re.I)
QUAL = re.compile(r"\b(only|limited to|up to|maximum of|not to exceed|subject to|assum(?:e|es|ed|ing)|standard|allowance|based on|unless|one session|budgetary)\b", re.I)
RATE = re.compile(r"\bper\s+(day|hour|hr|diem|visit|trip)\b|/\s*(?:day|hr|hour)\b", re.I)
BASE_CUES = [r"base bid", r"lump sum", r"total net price", r"net price", r"total price", r"grand total", r"bid price", r"our price", r"total\b"]
LEAD = re.compile(r"(\d{1,3})\s*(?:-|to|–)\s*(\d{1,3})\s*(?:weeks|wks)|(\d{1,3})\s*(?:weeks|wks)", re.I)
LEAD_CUE = re.compile(r"\b(lead time|ship|shipment|deliver|delivery|aro|after receipt|after approv|after release|weeks after)\b", re.I)
DEVIATION_CUE = re.compile(r"\b(in lieu of|instead of|alternative to the specified|alternate to the specified|take exception|exception to|deviat\w*|substitut\w*|or equal)\b", re.I)


@dataclass
class Segment:
    lines: list[Line]
    text: str
    context: str
    heading: str = ""


def segment(doc: Document) -> list[Segment]:
    """Split a bid into bullets / sentences, each tagged with its section context."""
    segs: list[Segment] = []
    context, heading = "none", ""
    para: list[Line] = []
    bullet: Optional[Segment] = None
    after_blank = False
    bullet_indent = 0

    def flush_para():
        nonlocal para
        if not para:
            return
        joined, offs = "", []
        for j, l in enumerate(para):
            start = len(joined)
            t = clean_leaders(l.text.strip())
            nxt = para[j + 1].text.strip() if j + 1 < len(para) else ""
            hard = bool(re.search(r"[\d)]$", t)) and nxt[:1].isupper()  # '...$981,600.00' then 'Factory ...'
            joined += t + ("\n" if hard else " ")
            offs.append((start, len(joined), l))
        bounds = [0] + [m.end() for m in re.finditer(r"(?<=[.!?])\s+(?=[A-Z(\"])|\n", joined)] + [len(joined)]
        for s, e in zip(bounds, bounds[1:]):
            sent = joined[s:e].strip()
            if len(sent) < 3:
                continue
            ls = [l for (a, b, l) in offs if a < e and b > s]
            segs.append(Segment(ls, sent, context, heading))
        para = []

    for line in doc.lines:
        raw = line.text.strip()
        if is_furniture(raw):
            continue
        if not raw:
            flush_para()
            bullet = None
            after_blank = True
            continue
        t = clean_leaders(raw)
        head_text = t.rstrip(":").strip()
        matched = None
        for ctx, rx in HEADINGS:
            m = rx.match(head_text)
            if m:
                rest = t[m.end():].lstrip(" :-–")
                is_heading_line = len(head_text) < 60 and (t.endswith(":") or head_text.isupper() or not rest)
                inline = t[m.end():m.end() + 2].strip().startswith(":") and rest
                if is_heading_line or inline:
                    matched = (ctx, rest if inline else "")
                break
        if matched:
            flush_para()
            context, heading = matched[0], head_text
            bullet = None
            after_blank = False
            if matched[1]:
                segs.append(Segment([line], matched[1], context, heading))
            continue
        is_bullet = bool(BULLET.match(raw) or OPT_BULLET.match(raw))
        if after_blank and not is_bullet:
            context, heading = ("none", "") if context not in ("pricing",) else (context, heading)
        after_blank = False
        if is_bullet:
            flush_para()
            bullet = Segment([line], BULLET.sub("", t, count=1).strip(), context, heading)
            bullet_indent = len(line.text) - len(line.text.lstrip())
            segs.append(bullet)
        elif bullet is not None and ((len(line.text) - len(line.text.lstrip())) > bullet_indent or not t[:1].isupper()):
            bullet.lines.append(line)
            bullet.text += " " + t
        else:
            bullet = None
            para.append(line)
    flush_para()
    return segs


def _clauses(seg: Segment) -> list[str]:
    return [c.strip() for c in re.split(r";", seg.text) if c.strip()]


def _local(text: str, start: int, end: int) -> str:
    """Local clause around a match: bounded by ',', ';', '.', '(' boundaries but keeps parentheticals."""
    lefts = [m.start() for m in DELIM.finditer(text, 0, start)]
    left = lefts[-1] if lefts else -1
    m = DELIM.search(text, end)
    right = m.start() if m else len(text)
    # include a trailing parenthetical that starts right after the match
    p = text.find("(", end)
    if p != -1 and p <= right + 1:
        q = text.find(")", p)
        right = max(right, q + 1 if q != -1 else right)
    return text[left + 1:right]


@dataclass
class Mention:
    scope_id: str
    status: ScopeStatus
    price: Optional[float]
    optional: bool
    hidden: bool
    seg: Segment
    confidence: float
    note: str = ""


def _syn_patterns(item_id: str, tax: dict) -> list[re.Pattern]:
    syns = tax.get(item_id, {}).get("synonyms", [])
    return [re.compile(r"(?<![a-z0-9])" + re.escape(s) + r"(?:s|es)?(?![a-z0-9])", re.I) for s in syns]


def classify(seg: Segment, scope_ids: list[str], tax: dict) -> list[Mention]:
    out: list[Mention] = []
    for clause in _clauses(seg):
        for sid in scope_ids:
            if sid == "equipment":
                continue  # equipment is handled via base price
            for rx in _syn_patterns(sid, tax):
                m = rx.search(clause)
                if not m:
                    continue
                local = _local(clause, m.start(), m.end())
                qlocal = next((part for part in re.split(r"\band\b", local) if rx.search(part)), local)
                money = parse_money(local)
                if not money and len(_scope_hits(clause, scope_ids, tax)) == 1:
                    money = parse_money(clause)
                rate = bool(RATE.search(local) or (money and RATE.search(clause)))
                price = None if (rate or not money) else money[0][0]
                note = ""
                conf_ = 0.9
                if OPTIONAL.search(local) or (OPTIONAL.search(clause) and len(_scope_hits(clause, scope_ids, tax)) == 1):
                    status, opt = ST.EXCLUDED, True
                    note = "Offered only as an optional adder" + (" (unit rate, not lump sum)" if rate else "")
                elif EXCL.search(clause) and not INCL.search(EXCL.sub(" ", local)):
                    status, opt = ST.EXCLUDED, False
                elif INCL.search(EXCL.sub(" ", clause)) or seg.context in ("inclusions", "pricing"):
                    status, opt = (ST.QUALIFIED if QUAL.search(qlocal) else ST.INCLUDED), False
                    if status == ST.QUALIFIED:
                        note = "Included with a limiting qualifier: '" + QUAL.search(qlocal).group(0) + "'"
                elif seg.context == "exclusions":
                    status, opt = ST.EXCLUDED, False
                elif seg.context == "deviations":
                    status, opt = ST.QUALIFIED, False
                    note = "Mentioned under deviations/exceptions"
                else:
                    status, opt, conf_ = (ST.QUALIFIED if QUAL.search(qlocal) else ST.INCLUDED), False, 0.5
                    note = "Mentioned without an explicit include/exclude statement: confirm with bidder"
                hidden = status == ST.EXCLUDED and seg.context not in ("exclusions", "pricing")
                out.append(Mention(sid, status, price, opt, hidden, seg, conf_, note))
                break
    return out


def _scope_hits(clause: str, scope_ids: list[str], tax: dict) -> list[str]:
    return [sid for sid in scope_ids if sid != "equipment" and any(rx.search(clause) for rx in _syn_patterns(sid, tax))]


def _cite(doc: Document, seg: Segment) -> Citation:
    """Cite the segment's lines; quote just the sentence when it appears verbatim in them."""
    span = " ".join(l.text.strip() for l in seg.lines)
    quote = seg.text if seg.text and seg.text in span else None
    return doc.cite(seg.lines[0], seg.lines[-1], quote=quote)


def _conditions(doc: Document, segs: list[Segment]) -> tuple[list[Condition], list[Condition]]:
    conds: list[Condition] = []
    devs: list[Condition] = []
    for seg in segs:
        t = seg.text
        low = t.lower()
        c = _cite(doc, seg)
        m = re.search(r"valid(?:ity)?\b[^.]{0,30}?(\d{1,3})\s*(?:calendar\s+)?days", low) or re.search(r"validity:?\s*(\d{1,3})\s*days", low)
        if m:
            d = int(m.group(1))
            sev = "high" if d < 30 else "medium" if d < 60 else "low"
            conds.append(Condition(category=CC.VALIDITY, text=t, severity=sev, why=f"Price valid {d} days; award must happen inside this window or the price can move.", citation=c))
        if re.search(r"escalat|surcharge|price adjustment|in effect at (?:the )?time of shipment|comex|index", low) and not re.search(r"\bfirm for\b", low):
            capped = bool(re.search(r"\bcap(?:ped)?\b|not to exceed|maximum of", low))
            conds.append(Condition(category=CC.ESCALATION, text=t, severity="medium" if capped else "high",
                                   why=("Escalation is capped." if capped else "Open-ended price escalation: final price is unknown at award."), citation=c))
        if re.search(r"tariff|dut(?:y|ies)", low):
            conds.append(Condition(category=CC.TARIFF, text=t, severity="high" if re.search(r"pass(?:ed)? through|at cost|buyer|purchaser", low) else "medium",
                                   why="Tariff/duty risk is passed to the buyer.", citation=c))
        pays = [int(x) for x in re.findall(r"(\d{1,3})\s*%\s*(?:with|at|upon|on)\s*(?:order|award|po|signing|contract|release|drawing approval|approval)", low)]
        if pays:
            pre = sum(pays)
            sev = "high" if pre >= 50 else "medium" if pre >= 25 else "low"
            conds.append(Condition(category=CC.PAYMENT, text=t, severity=sev, why=f"{pre}% payable before delivery (cash exposure before equipment ships).", citation=c))
        if re.search(r"liquidated|consequential", low) and re.search(r"not (?:be )?liable|exclud|no liability|waive", low):
            conds.append(Condition(category=CC.LIABILITY, text=t, severity="medium", why="Bidder refuses liquidated/consequential damages; delay risk stays with the buyer.", citation=c))
        if DEVIATION_CUE.search(t) or seg.context == "deviations":
            devs.append(Condition(category=CC.DEVIATION, text=t, severity="high", why="Bidder declares an alternative/exception to the specification.", citation=c))
    return conds, devs


def _base_price(doc: Document, segs: list[Segment]) -> tuple[Optional[float], Optional[Citation]]:
    for cue in BASE_CUES:
        best = None
        for seg in segs:
            if OPTIONAL.search(seg.text):
                continue
            if re.search(r"\b" + cue, seg.text, re.I):
                money = parse_money(seg.text)
                if money:
                    v = max(m[0] for m in money)
                    if best is None or v > best[0]:
                        best = (v, seg)
        if best:
            return best[0], _cite(doc, best[1])
    # fallback: largest amount not offered as an option/adder/rate (flagged as inferred by caller)
    cands = [(max(m[0] for m in parse_money(seg.text)), seg) for seg in segs
             if parse_money(seg.text) and not OPTIONAL.search(seg.text) and not RATE.search(seg.text)]
    if cands:
        v, seg = max(cands, key=lambda t: t[0])
        c = _cite(doc, seg)
        c.locator = (c.locator or "") + " (inferred: largest firm amount)"
        return v, c
    return None, None


def _lead_time(doc: Document, segs: list[Segment]) -> tuple[Optional[tuple[float, float]], Optional[Citation]]:
    best = None
    for seg in segs:
        for clause in re.split(r";", seg.text):
            if not LEAD_CUE.search(clause) and seg.context not in ("commercial",):
                continue
            if re.search(r"submittal", clause, re.I) and not re.search(r"ship|deliver|lead time", clause, re.I):
                continue
            for m in LEAD.finditer(clause):
                lo, hi = (float(m.group(1)), float(m.group(2))) if m.group(1) else (float(m.group(3)), float(m.group(3)))
                if best is None or hi > best[0][1]:
                    best = ((lo, hi), seg)
    if best:
        return best[0], _cite(doc, best[1])
    return None, None


def _vendor_name(doc: Document) -> Optional[str]:
    for l in doc.lines[:5]:
        t = l.text.strip()
        if t and len(t) < 90:
            return re.sub(r"\s*\((?:fictional|sample)[^)]*\)", "", t, flags=re.I).strip()
    return None


def _warranty_months(text: str) -> Optional[float]:
    m = re.search(r"(\d{1,3})\s*(months?|years?)", text, re.I)
    if not m:
        return None
    v = float(m.group(1))
    return v * 12 if m.group(2).lower().startswith("y") else v


def _llm_resolve(cells_low: list[tuple[str, str, Mention]], doc: Document, llm: LLM) -> None:
    """Ask a model to settle mentions the rules could only infer (confidence 0.6). Grounded only."""
    for bid, sid, mn in cells_low:
        prompt = ("Does this bid text INCLUDE, EXCLUDE or QUALIFY the scope item? Return JSON "
                  '{"status":"INCLUDED|EXCLUDED|QUALIFIED","quote":"<verbatim words from the text that show it>"}'
                  f"\nSCOPE ITEM: {sid}\nTEXT: {mn.seg.text}")
        data = llm.json(prompt)
        if not isinstance(data, dict):
            continue
        st = str(data.get("status", "")).upper()
        q = str(data.get("quote", ""))
        c = Citation(doc_id=doc.doc_id, quote=q, page=mn.seg.lines[0].page, line_start=mn.seg.lines[0].line_no,
                     line_end=mn.seg.lines[-1].line_no)
        if st in ST.__members__ and st != "SILENT" and q and norm(q) in norm(mn.seg.text) and verify_citation(c, doc):
            mn.status = ST[st]
            mn.confidence = 0.75
            mn.note = (mn.note + "; " if mn.note else "") + "classified by model with verified quote"
            mn.hidden = mn.status == ST.EXCLUDED and mn.seg.context not in ("exclusions", "pricing")


def level_bids(bids: list[DocumentRef | str | Document], spec: DocumentRef | str | RequirementSet | None = None,
               scope_items: list[ScopeItem] | None = None,
               compliance: dict[str, ComplianceReport] | None = None,
               plug_overrides: dict[str, dict[str, float]] | None = None,
               bidder_ids: list[str] | None = None, llm: LLM | None = None) -> BidLevelingReport:
    """Level bids. `compliance` maps bidder_id -> ComplianceReport (from check_compliance) and, when
    given, disqualifies bidders whose submittal is REJECTED and records undeclared deviations.
    `plug_overrides` lets an estimator supply allowances: {bidder_id: {scope_id: amount}}."""
    run = Run("bid_leveling")
    tax = knowledge("scope")["items"]
    llm = llm or LLM()
    reqs: Optional[RequirementSet] = None
    if isinstance(spec, RequirementSet):
        reqs = spec
    elif spec is not None:
        from .requirements import extract_requirements
        reqs = extract_requirements(spec)
    if scope_items is None:
        scope_items = reqs.scope_items if reqs else [ScopeItem(scope_id=k, name=v["name"], critical=bool(v.get("critical"))) for k, v in tax.items()]
    scope_ids = [s.scope_id for s in scope_items]
    spec_warranty = None
    if reqs:
        w = [r for r in reqs.requirements if r.parameter == "warranty" and r.value]
        spec_warranty = (w[0].value / 30.4375) if w else None

    docs: list[Document] = [b if isinstance(b, Document) else load_document(b) for b in bids]
    ids = bidder_ids or [Path(d.doc_id).stem.split("_")[0] for d in docs]
    summaries: list[BidSummary] = []
    cells: dict[str, dict[str, ScopeCell]] = {}
    low_conf: list[tuple[str, str, Mention]] = []
    doc_by_bid = dict(zip(ids, docs))

    for bid_id, doc in zip(ids, docs):
        segs = segment(doc)
        mentions: dict[str, list[Mention]] = {}
        for seg in segs:
            for mn in classify(seg, scope_ids, tax):
                mentions.setdefault(mn.scope_id, []).append(mn)
        if llm.enabled:
            for sid, ms in mentions.items():
                low_conf += [(bid_id, sid, mn) for mn in ms if mn.confidence < 0.6]
            _llm_resolve([x for x in low_conf if x[0] == bid_id], doc, llm)
        base, base_cite = _base_price(doc, segs)
        lead, lead_cite = _lead_time(doc, segs)
        conds, devs = _conditions(doc, segs)
        row: dict[str, ScopeCell] = {}
        for s in scope_items:
            ms = mentions.get(s.scope_id, [])
            if s.scope_id == "equipment":
                row[s.scope_id] = ScopeCell(status=ST.INCLUDED if base is not None else ST.SILENT,
                                            citations=[base_cite] if base_cite else [], confidence=0.9 if base else 0.3)
                continue
            if not ms:
                row[s.scope_id] = ScopeCell(status=ST.SILENT, confidence=0.85)
                continue
            statuses = {m.status for m in ms}
            excl = [m for m in ms if m.status == ST.EXCLUDED]
            if excl:
                chosen = excl[0]
                priced = next((m for m in excl if m.price is not None), None)
                cell = ScopeCell(status=ST.EXCLUDED, price=(priced or chosen).price, optional_adder=any(m.optional for m in excl),
                                 hidden=all(m.hidden for m in excl), citations=[_cite(doc, m.seg) for m in excl][:3],
                                 confidence=min(m.confidence for m in excl))
                if ST.INCLUDED in statuses and not any(m.optional for m in excl):
                    cell.confidence = 0.5
                    cell.citations += [_cite(doc, m.seg) for m in ms if m.status == ST.INCLUDED][:1]
            elif ST.QUALIFIED in statuses:
                q = [m for m in ms if m.status == ST.QUALIFIED]
                cell = ScopeCell(status=ST.QUALIFIED, price=next((m.price for m in ms if m.price), None),
                                 citations=[_cite(doc, m.seg) for m in q][:2], confidence=min(m.confidence for m in q))
            else:
                cell = ScopeCell(status=ST.INCLUDED, price=next((m.price for m in ms if m.price), None),
                                 citations=[_cite(doc, m.seg) for m in ms][:2], confidence=max(m.confidence for m in ms))
            # warranty shorter than spec -> qualified
            if s.scope_id == "warranty" and spec_warranty and cell.status == ST.INCLUDED:
                months = [x for x in (_warranty_months(m.seg.text) for m in ms) if x]
                if months and max(months) + 0.5 < spec_warranty:
                    cell.status = ST.QUALIFIED
            row[s.scope_id] = cell
        cells[bid_id] = row
        summaries.append(BidSummary(
            bidder_id=bid_id, vendor_name=_vendor_name(doc), doc_id=doc.doc_id, base_price=base,
            base_price_citation=base_cite, quoted_lead_time_weeks=lead, lead_time_citation=lead_cite,
            conditions=conds, declared_deviations=devs))

    # ------------------------------------------------------------------ plugs
    by_id = {s.bidder_id: s for s in summaries}
    for s in scope_items:
        if s.scope_id == "equipment":
            continue
        for bid_id in ids:
            cell = cells[bid_id][s.scope_id]
            if cell.status not in (ST.EXCLUDED, ST.SILENT):
                continue
            summ = by_id[bid_id]
            override = (plug_overrides or {}).get(bid_id, {}).get(s.scope_id)
            if override is not None:
                summ.plugs.append(Plug(scope_id=s.scope_id, amount=float(override), basis="Estimator allowance supplied by caller"))
                continue
            if cell.price is not None and cell.optional_adder:
                summ.plugs.append(Plug(scope_id=s.scope_id, amount=cell.price,
                                       basis=f"{bid_id}'s own optional adder price", citations=cell.citations[:1]))
                continue
            others = [(o, cells[o][s.scope_id]) for o in ids if o != bid_id and cells[o][s.scope_id].price is not None]
            if others:
                vals = [c.price for _, c in others]
                summ.plugs.append(Plug(scope_id=s.scope_id, amount=float(statistics.median(vals)),
                                       basis="Median of itemized prices for this scope from " + ", ".join(o for o, _ in others)
                                             + " (other bidders' prices; verify they cover the same gap)",
                                       citations=[c.citations[0] for _, c in others if c.citations]))
            else:
                summ.plugs.append(Plug(scope_id=s.scope_id, amount=None,
                                       basis="No bidder itemized this scope; estimator must supply an allowance"))
                summ.unpriced_gaps.append(s.scope_id)

    # ------------------------------------------------------------------ compliance + risk
    hr = HumanReview()
    for summ in summaries:
        summ.leveled_price = None if summ.base_price is None else summ.base_price + sum(p.amount or 0 for p in summ.plugs)
        pts, notes = 0.0, []
        for c in summ.conditions:
            pts += {"high": 3, "medium": 1.5, "low": 0.5}[c.severity]
            if c.severity != "low":
                notes.append(f"{c.category.value}: {c.why}")
        hidden = [sid for sid, cell in cells[summ.bidder_id].items() if cell.hidden]
        if hidden:
            pts += len(hidden)
            notes.append("Hidden exclusions outside the Exclusions section: " + ", ".join(hidden))
        crit_gaps = [g for g in summ.unpriced_gaps if next(si for si in scope_items if si.scope_id == g).critical]
        pts += 2 * len(crit_gaps)
        if compliance and summ.bidder_id in compliance:
            cr = compliance[summ.bidder_id]
            summ.compliance_action = cr.recommended_action
            declared = " ".join(norm(d.text) for d in summ.declared_deviations)
            for it in cr.items:
                if it.status.value == "DEVIATES" and it.requirement.critical:
                    key = (it.found or "").lower()
                    if not key or key not in declared:
                        summ.undeclared_deviations.append(f"{it.requirement.req_id} {it.requirement.label}: {it.explanation}")
            if cr.recommended_action == SubmittalAction.REJECTED:
                summ.disqualified = True
                notes.append("Submittal REJECTED by compliance check")
            elif cr.recommended_action == SubmittalAction.REVISE_AND_RESUBMIT:
                pts += 4
                notes.append("Submittal needs revise-and-resubmit")
            if summ.undeclared_deviations:
                notes.append(f"{len(summ.undeclared_deviations)} critical deviation(s) not declared in the bid")
        elif summ.declared_deviations:
            summ.disqualified = True
            notes.append("Declares an alternative to the specified product; disqualified pending engineering review")
        summ.risk_points, summ.risk_notes = round(pts, 1), notes
        if summ.base_price is None:
            hr.add(f"{summ.bidder_id}: could not find a base price in the bid.")
            summ.disqualified = True
        elif summ.base_price_citation and "inferred" in (summ.base_price_citation.locator or ""):
            hr.add(f"{summ.bidder_id}: base price ${summ.base_price:,.0f} inferred as the largest firm amount (no 'base bid/total' label); confirm.")
        inferred = [sid for sid, cell in cells[summ.bidder_id].items() if cell.confidence < 0.6 and sid != "equipment"]
        if inferred:
            summ.risk_notes.append("Scope inferred without explicit include/exclude wording: " + ", ".join(inferred))

    eligible = sorted([s for s in summaries if not s.disqualified and s.leveled_price is not None], key=lambda s: (s.leveled_price, s.risk_points))
    for i, s in enumerate(eligible, 1):
        s.rank = i
    reasons, rcites = [], []
    award = eligible[0] if eligible else None
    runner = eligible[1] if len(eligible) > 1 else None
    margin = None
    if award:
        plug_total = sum(p.amount or 0 for p in award.plugs)
        reasons.append(f"{award.bidder_id} has the lowest leveled price among eligible bids: ${award.leveled_price:,.0f} "
                       f"(base ${award.base_price:,.0f} + ${plug_total:,.0f} to cover gaps).")
        if award.base_price_citation:
            rcites.append(award.base_price_citation)
        if runner:
            margin = (runner.leveled_price - award.leveled_price) / award.leveled_price * 100
            reasons.append(f"Runner-up {runner.bidder_id} is {margin:.1f}% higher at ${runner.leveled_price:,.0f}.")
            if margin < 3:
                hr.add(f"Leveled prices of {award.bidder_id} and {runner.bidder_id} are within {margin:.1f}%: inside estimating error; decide on risk and schedule, not price.")
        if award.unpriced_gaps:
            hr.add(f"{award.bidder_id} has unpriced gaps ({', '.join(award.unpriced_gaps)}); leveled price is a lower bound.")
        for note in award.risk_notes:
            reasons.append(f"Watch: {note}")
    for s in summaries:
        if s.disqualified:
            reasons.append(f"{s.bidder_id} not recommended: " + "; ".join(n for n in s.risk_notes if "REJECTED" in n or "alternative" in n or "base price" in n) or "disqualified")
        low_base = s.base_price is not None and award is not None and s.base_price < award.base_price
        if s.disqualified and low_base:
            reasons.append(f"Note: {s.bidder_id} has the lowest base price (${s.base_price:,.0f}) but it does not meet the specification.")
    if not award:
        hr.add("No eligible bid: every bid is disqualified or unpriced.")
    low_cells = sum(1 for r in cells.values() for c in r.values() if c.confidence < 0.6)
    if low_cells:
        hr.add(f"{low_cells} scope cell(s) were inferred without an explicit include/exclude statement.")
    score = 0.92
    if margin is not None and margin < 3:
        score -= 0.25
    if award:
        score -= 0.06 * len(award.unpriced_gaps)
    score -= 0.02 * low_cells
    if not award:
        score = 0.2
    matrix = [ScopeLine(scope=s, cells={b: cells[b][s.scope_id] for b in ids}) for s in scope_items]
    if llm.enabled:
        run.models.append(llm.usage)
    return BidLevelingReport(
        meta=run.meta(), package=(reqs.package if reqs else None), bidders=summaries, matrix=matrix,
        recommendation=AwardRecommendation(award_to=award.bidder_id if award else None, runner_up=runner.bidder_id if runner else None,
                                           margin_pct=round(margin, 2) if margin is not None else None, reasons=reasons, citations=rcites),
        confidence=conf(score, f"Margin {margin:.1f}% to runner-up; {len(award.unpriced_gaps) if award else 0} unpriced gap(s); {low_cells} inferred cell(s)." if margin is not None else "Single or no eligible bid."),
        human_review=hr)
