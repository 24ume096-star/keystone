"""Specialist 0 — Requirement extractor.

Reads a CSI-format specification section (PDF/DOCX/TXT) and turns every checkable
requirement into a structured `Requirement` with its parameter, operator, value in base
units, criticality and a page/line citation. Also derives the procurement scope baseline
(testing, training, start-up...) that bid leveling lines bids up against.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from ..common import Run, conf, knowledge, verify_citation
from ..docs import Document, Line, is_furniture, load_document, norm
from ..llm import LLM
from ..schemas import (Citation, DocumentRef, HumanReview, ReqKind, Requirement, RequirementSet,
                       ScopeItem)
from ..units import Quantity, clean_leaders, numbers_in, parse_quantities

PART_RE = re.compile(r"^\s*PART\s+(\d)\b", re.I)
ART_RE = re.compile(r"^\s*(\d{1,2}\.\d{1,2})\s+([A-Z][A-Z0-9 ,&/()'\-]{2,})\s*$")
ITEM_RES = [
    (1, re.compile(r"^\s*([A-Z])\.\s+(.*)$")),
    (2, re.compile(r"^\s*(\d{1,2})\.\s+(.*)$")),
    (3, re.compile(r"^\s*([a-z])\.\s+(.*)$")),
]
SECTION_RE = re.compile(r"SECTION\s+(\d{2}\s?\d{2}\s?\d{2}(?:\.\d+)?)\s*[-–—:]?\s*(.*)", re.I)
STD_RE = re.compile(r"\b(UL\s*\d{2,4}[A-Z]?|(?:IEEE|ANSI)\s*C37\.\d+(?:\.\d+)?|IEC\s*\d{4,5}(?:-\d+)*|NEMA\s+[A-Z]{2,3}\s*\d+(?:\.\d+)?|NFPA\s*\d+[A-Z]?)\b", re.I)
LISTING_CUE = re.compile(r"\b(listed|labeled|labelled|comply|complies|conform|per|tested|in accordance|accordance|constructed|built to|certified)\b", re.I)
GE_CUE = re.compile(r"(minimum|min\.|not less than|at least|no less than|or greater|or higher|or more|or larger|≥|>=)", re.I)
LE_CUE = re.compile(r"(maximum|max\.|not to exceed|not exceed|shall not exceed|or less|no more than|no greater than|up to|≤|<=)", re.I)
PRESENCE_CUE = re.compile(r"^\s*(provide|furnish|include|equip|supply)\b|\bshall (be provided|include|have)\b", re.I)


def norm_std(s: str) -> str:
    s = re.sub(r"\s+", " ", s.upper()).strip()
    s = re.sub(r"^(UL|IEC|NFPA)\s*", r"\1 ", s)
    s = re.sub(r"^(IEEE|ANSI)\s*C", r"\1 C", s)
    return s


@dataclass
class Item:
    part: Optional[int]
    article: Optional[str]
    article_title: str
    label: str  # e.g. 'A' or 'A.1'
    lines: list[Line] = field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join(l.text.strip() for l in self.lines if l.text.strip())

    @property
    def body(self) -> str:
        """Item text without its enumerator ('A. ', '1. ')."""
        return clean_leaders(re.sub(r"^\s*(?:[A-Z]|\d{1,2}|[a-z])\.\s+", "", self.text))

    @property
    def ref(self) -> str:
        return f"{self.article}.{self.label}" if self.article else self.label


def parse_items(doc: Document) -> tuple[list[Item], Optional[str]]:
    """Split a spec into enumerated items, tracking PART and article numbers."""
    items: list[Item] = []
    part: Optional[int] = None
    article: Optional[str] = None
    title = ""
    stack: dict[int, str] = {}
    cur: Optional[Item] = None
    package = None
    for line in doc.lines:
        t = line.text.strip()
        if not t or is_furniture(t):
            continue
        if package is None:
            m = SECTION_RE.search(t)
            if m:
                package = f"{m.group(1)} {m.group(2).strip()}".strip()
                continue
        m = PART_RE.match(t)
        if m:
            part, article, cur, stack = int(m.group(1)), None, None, {}
            continue
        m = ART_RE.match(t)
        if m:
            article, title, cur, stack = m.group(1), m.group(2).strip(), None, {}
            continue
        matched = False
        for level, rx in ITEM_RES:
            m = rx.match(t)
            if m:
                stack = {k: v for k, v in stack.items() if k < level}
                stack[level] = m.group(1)
                label = ".".join(stack[k] for k in sorted(stack))
                cur = Item(part, article, title, label, [line])
                items.append(cur)
                matched = True
                break
        if not matched:
            if t.startswith("END OF SECTION"):
                cur = None
            elif cur is not None:
                cur.lines.append(line)
    return items, package


def _clause_bounds(text: str, pos: int) -> tuple[int, int]:
    """Clause = text between separators (; , .) around pos, extended to item lead label."""
    left = max(text.rfind(";", 0, pos), text.rfind(". ", 0, pos))
    right_candidates = [i for i in (text.find(";", pos), text.find(". ", pos)) if i != -1]
    right = min(right_candidates) if right_candidates else len(text)
    return left + 1, right


def _find_label(text: str, q: Quantity, lex: dict) -> tuple[Optional[str], Optional[str]]:
    """Pick the lexicon parameter whose label is closest to this quantity in the same clause."""
    lo, hi = _clause_bounds(text, q.start)
    best = None
    low = text.lower()
    for key, p in lex.items():
        if p.get("dim") != q.dim:
            continue
        for lab in sorted(p["labels"], key=len, reverse=True):
            for m in re.finditer(r"(?<![a-z])" + re.escape(lab) + r"(?![a-z])", low):
                # label must be in the same clause, or be the item's lead label (before ':')
                lead = low.find(":")
                in_clause = lo <= m.start() <= hi
                is_lead = lead != -1 and m.end() <= lead + 1
                if not (in_clause or is_lead):
                    continue
                dist = (q.start - m.start()) if m.start() <= q.start else 2 * (m.start() - q.start)
                dist += 0 if in_clause else 200
                if best is None or dist < best[0]:
                    best = (dist, key, text[m.start():m.end()])
                break
    if best:
        return best[1], best[2]
    return None, None


def _lead_label(text: str) -> str:
    if ":" in text[:80]:
        return text.split(":", 1)[0].strip()
    m = re.match(r"^(.{3,60}?)\s+(?:shall|must|to be|rated|with)\b", text, re.I)
    return m.group(1).strip() if m else text[:50].strip()


def _operator(text: str, q: Quantity, default: str, prev_end: int = 0) -> str:
    before = text[max(0, q.start - 45, prev_end): q.start]
    after = text[q.end: q.end + 20]
    if GE_CUE.search(before) or re.match(r"\s*(or greater|or higher|or more|minimum|min\b)", after, re.I):
        return ">="
    if LE_CUE.search(before) or re.match(r"\s*(or less|maximum|max\b)", after, re.I):
        return "<="
    return default


def _is_context_quantity(text: str, q: Quantity) -> bool:
    """'100 kA at 480 V' -> the 480 V is context for the kA rating, not its own requirement."""
    before = text[max(0, q.start - 4): q.start].lower()
    return before.strip().endswith("at") or before.strip().endswith("@")


def extract_from_item(item: Item, doc: Document, lex: dict, groups: dict) -> list[Requirement]:
    text = item.body
    cite = doc.cite(item.lines[0], item.lines[-1])
    reqs: list[Requirement] = []
    lead = _lead_label(text)
    section = f"{item.article} {item.article_title}".strip() if item.article else None

    def add(**kw):
        n = len(reqs) + 1
        reqs.append(Requirement(req_id=f"{item.ref}-{n}", section=section, text=text, citation=cite, **kw))

    # 1) standards (listing / compliance statements)
    if LISTING_CUE.search(text):
        for m in STD_RE.finditer(text):
            std = norm_std(m.group(1))
            if std.startswith("NFPA"):
                continue  # code compliance, not a product listing
            add(parameter="standard", label=std, kind=ReqKind.STANDARD, operator="includes",
                values=[std], critical=True)

    # 2) numeric ratings
    prev_end = 0
    for q in parse_quantities(text):
        q_prev_end, prev_end = prev_end, q.end
        if _is_context_quantity(text, q):
            continue
        key, label = _find_label(text, q, lex)
        if key is None:
            continue  # unlabeled numbers are not checkable requirements
        p = lex[key]
        if "min_value" in p and q.value < p["min_value"]:
            continue
        if "max_value" in p and q.value > p["max_value"]:
            continue
        if any(r.parameter == key and r.value == q.value for r in reqs):
            continue
        add(parameter=key, label=label or lead, kind=ReqKind.NUMERIC,
            operator=_operator(text, q, p.get("default_op", "=="), q_prev_end), value=q.value, unit=q.unit,
            critical=bool(p.get("critical")))

    # 3) categorical via extract regex
    for key, p in lex.items():
        if p.get("dim") != "categorical" or not p.get("extract"):
            continue
        for m in re.finditer(p["extract"], text, re.I):
            val = (p.get("value_prefix", "") + "-".join(g for g in m.groups() if g)).upper().replace("NEMA ", "NEMA ")
            if key == "phase_wire":
                val = f"{m.group(1)}-phase {m.group(2)}-wire"
            add(parameter=key, label=lead, kind=ReqKind.CATEGORICAL, operator="==", values=[val],
                critical=bool(p.get("critical")))
            break

    # 4) categorical groups (material, plating, mounting...)
    low = text.lower()
    for gkey, g in groups.items():
        found = []
        for canon, syns in g["values"].items():
            for s in syns:
                if re.search(r"(?<![a-z0-9])" + s + r"(?![a-z0-9])", low):
                    found.append(canon)
                    break
        if not found:
            continue
        if not any(re.search(r"(?<![a-z])" + re.escape(s) + r"(?![a-z])", low) for s in g["subject"]):
            continue
        add(parameter=gkey, label=lead, kind=ReqKind.CATEGORICAL, operator="in", values=found[:1],
            critical=bool(g.get("critical")))

    # 5) presence ("Provide ...") when nothing more specific was found
    if not reqs and PRESENCE_CUE.search(text) and item.part in (2, None):
        add(parameter="presence", label=lead, kind=ReqKind.PRESENCE, operator="includes",
            values=[text], critical=False)
    return reqs


def _scope_from_spec(doc: Document, items: list[Item]) -> list[ScopeItem]:
    tax = knowledge("scope")["items"]
    out: list[ScopeItem] = []
    by_others = re.compile(r"\bby (others|owner|contractor|the contractor|div(?:ision)?\.? \d+)\b", re.I)
    for sid, s in tax.items():
        hit: Optional[Item] = None
        lead_hit: Optional[Item] = None
        for it in items:
            low = it.body.lower()
            if by_others.search(low):
                continue
            pats = [r"(?<![a-z])" + re.escape(syn) + r"(?![a-z])" for syn in s["synonyms"]]
            if any(re.search(p, low) for p in pats):
                hit = hit or it
                lead = _lead_label(it.body).lower()
                if lead_hit is None and any(re.search(p, lead) for p in pats):
                    lead_hit = it
        if sid == "equipment":
            summary = next((it for it in items if "SUMMARY" in (it.article_title or "").upper()), None)
            lead_hit = summary or lead_hit
        hit = lead_hit or hit
        if hit is not None:
            out.append(ScopeItem(scope_id=sid, name=s["name"], critical=bool(s.get("critical")), source="spec",
                                 citation=doc.cite(hit.lines[0], hit.lines[-1])))
        elif s.get("always"):
            out.append(ScopeItem(scope_id=sid, name=s["name"], critical=bool(s.get("critical")), source="taxonomy"))
    return out


def _in_scope(item: Item, has_parts: bool) -> bool:
    if not has_parts:
        return True
    if item.part == 2:
        return True
    title = (item.article_title or "").upper()
    return item.part == 1 and any(k in title for k in ("QUALITY ASSURANCE", "WARRANTY", "PERFORMANCE", "REFERENCES"))


def _llm_extract(item: Item, doc: Document, llm: LLM, lex: dict) -> list[Requirement]:
    """Ask a model for requirements the rules missed; keep only grounded ones."""
    prompt = (
        "Extract checkable product requirements from this specification item. Return JSON "
        '{"requirements":[{"parameter":str,"operator":">=|<=|==|in","value":number|null,"unit":str|null,'
        '"values":[str],"quote":str}]}. parameter must be one of: '
        + ", ".join(list(lex.keys()) + ["other"]) + ".\n\nITEM:\n" + item.text)
    data = llm.json(prompt) or {}
    out = []
    cite_base = doc.cite(item.lines[0], item.lines[-1])
    for i, r in enumerate(data.get("requirements", []) if isinstance(data, dict) else []):
        quote = str(r.get("quote", ""))
        c = Citation(doc_id=doc.doc_id, quote=quote, page=cite_base.page, line_start=cite_base.line_start,
                     line_end=cite_base.line_end, locator=cite_base.locator)
        if not verify_citation(c, doc):
            continue  # hallucinated or paraphrased quote
        if r.get("value") is not None and not any(n.rstrip("0").rstrip(".") in {x.rstrip("0").rstrip(".") for x in numbers_in(quote)} for n in numbers_in(str(r["value"]))):
            # number must appear in the quote (allowing unit conversion is not allowed here)
            qs = parse_quantities(quote)
            if not qs:
                continue
        c.verified = True
        out.append(Requirement(
            req_id=f"{item.ref}-L{i + 1}", section=item.article, text=item.text, parameter=str(r.get("parameter", "other")),
            label=str(r.get("parameter", "other")), kind=ReqKind.NUMERIC if r.get("value") is not None else ReqKind.CATEGORICAL,
            operator=r.get("operator", "==") if r.get("operator") in (">=", "<=", "==", "in") else "==",
            value=(parse_quantities(quote)[0].value if parse_quantities(quote) else r.get("value")),
            unit=(parse_quantities(quote)[0].unit if parse_quantities(quote) else r.get("unit")),
            values=[str(v) for v in r.get("values", [])], critical=False, citation=c))
    return out


def extract_requirements(spec: DocumentRef | str | Document, llm: LLM | None = None) -> RequirementSet:
    run = Run("requirements")
    doc = spec if isinstance(spec, Document) else load_document(spec)
    lex = knowledge("lexicon")["parameters"]
    groups = knowledge("lexicon")["groups"]
    items, package = parse_items(doc)
    has_parts = any(i.part for i in items)
    reqs: list[Requirement] = []
    unparsed = 0
    llm = llm or LLM()
    for it in items:
        if not _in_scope(it, has_parts):
            continue
        r = extract_from_item(it, doc, lex, groups)
        if not r and llm.enabled:
            r = _llm_extract(it, doc, llm, lex)
        if not r:
            unparsed += 1
        reqs.extend(r)
    scope = _scope_from_spec(doc, items)
    hr = HumanReview()
    if not items:
        hr.add("No enumerated spec items found; document may not be a CSI-format specification.")
    if not reqs:
        hr.add("No checkable requirements extracted.")
    total = sum(1 for i in items if _in_scope(i, has_parts)) or 1
    coverage = 1 - unparsed / total
    if coverage < 0.6:
        hr.add(f"Only {coverage:.0%} of product items produced a structured requirement; a person should review the rest.")
    if llm.enabled:
        run.models.append(llm.usage)
    return RequirementSet(
        meta=run.meta(), spec_doc=doc.doc_id, package=package, requirements=reqs, scope_items=scope,
        confidence=conf(0.55 + 0.45 * coverage, f"{len(reqs)} requirements from {total} product items; {unparsed} items had no checkable value."),
        human_review=hr)
