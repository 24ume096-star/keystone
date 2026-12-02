"""Specialist 1 — Spec & submittal compliance.

Checks a supplier submittal / product data sheet against every requirement extracted from
the spec, line by line. Each requirement gets COMPLIES / DEVIATES / MISSING / NEEDS_REVIEW
with a citation into BOTH documents, a confidence, and a plain-English explanation.

Design choices that matter:
* Values are compared in base units (100 kA == 100,000 A).
* A number only counts as evidence if its own label points at the same parameter
  ('Interrupting rating 100 kA' can never satisfy 'short-circuit current rating').
* Conflicting values for the same parameter inside one submittal are flagged, not resolved.
* A known non-equivalent substitute standard (UL 891 offered for UL 1558) is a DEVIATION,
  not a MISSING.
"""
from __future__ import annotations

import re
from typing import Optional

from rapidfuzz import fuzz

from ..common import Run, conf, knowledge
from ..docs import Document, Line, load_document, norm
from ..schemas import (Citation, ComplianceItem, ComplianceReport, ComplianceStatus, DocumentRef,
                       HumanReview, ReqKind, Requirement, RequirementSet, SubmittalAction)
from ..units import Quantity, clean_leaders, fmt_value, parse_quantities
from .requirements import STD_RE, _find_label, _is_context_quantity, extract_requirements, norm_std

S = ComplianceStatus
OPTIONAL_CUE = re.compile(r"\b(available|optional|option|upon request|at additional cost|if required|can be supplied|not included|not provided|excluded)\b", re.I)
NEG_CUE = re.compile(r"\b(not|no|without|non)\b", re.I)
LIEU = re.compile(r"\b(in lieu of|instead of|in place of|rather than|as an alternate to)\b", re.I)
STOP = set("""a an the and or of for to on in at with each all per shall be is are as by from this that
provide provided furnish include including equip supply rated used main feeder breaker breakers""".split())


def _words(s: str) -> list[str]:
    return [w.rstrip("s") for w in re.findall(r"[a-z0-9][a-z0-9\-/]+", s.lower()) if w not in STOP and len(w) > 1]


def _std_regex(std: str) -> re.Pattern:
    body = re.escape(std).replace(r"\ ", r"\s*")
    return re.compile(r"(?<![A-Za-z0-9])" + body + r"(?![0-9])(?!\.\d)", re.I)


class Checker:
    def __init__(self, sub: Document):
        self.sub = sub
        lex = knowledge("lexicon")
        self.lex = lex["parameters"]
        self.groups = lex["groups"]
        self.stds = lex["standards"]
        self.lines = [l for l in sub.lines if l.text.strip()]
        # pre-parse quantities per line
        self.clean = {l.idx: clean_leaders(l.text) for l in self.lines}
        self.qty = {l.idx: parse_quantities(self.clean[l.idx]) for l in self.lines}

    # ------------------------------------------------------------------ helpers
    def cite(self, line: Line) -> Citation:
        return self.sub.cite(line)

    def _label_sim(self, req: Requirement, line: Line) -> float:
        return fuzz.partial_ratio(norm(req.label), norm(line.text)) / 100.0

    # ------------------------------------------------------------------ kinds
    def standard(self, req: Requirement) -> ComplianceItem:
        std = req.values[0]
        rx = _std_regex(std)
        hits = [l for l in self.lines if rx.search(l.text)]
        firm = [l for l in hits if not OPTIONAL_CUE.search(l.text)]
        if firm:
            return ComplianceItem(requirement=req, status=S.COMPLIES, found=std,
                                  explanation=f"Submittal states {std}.", evidence=[self.cite(firm[0])],
                                  confidence=conf(0.95, "Exact standard designation found."))
        conflicts = (self.stds.get(std) or {}).get("conflicts") or {}
        for other, why in conflicts.items():
            orx = _std_regex(other)
            oh = [l for l in self.lines if orx.search(l.text)]
            if oh:
                ev = [self.cite(oh[0])] + ([self.cite(hits[0])] if hits else [])
                return ComplianceItem(requirement=req, status=S.DEVIATES, found=other,
                                      explanation=f"Spec requires {std}; submittal offers {other}. {why}",
                                      evidence=ev, confidence=conf(0.93, "Known non-equivalent standard stated in submittal."))
        if hits:
            return ComplianceItem(requirement=req, status=S.NEEDS_REVIEW, found=hits[0].text.strip(),
                                  explanation=f"{std} is mentioned only as optional/conditional.",
                                  evidence=[self.cite(hits[0])], confidence=conf(0.6, "Mention is hedged (optional/available)."))
        return ComplianceItem(requirement=req, status=S.MISSING, explanation=f"No statement of {std} listing/compliance found.",
                              confidence=conf(0.85, "Standard designation absent from submittal."))

    def numeric(self, req: Requirement) -> ComplianceItem:
        p = self.lex.get(req.parameter, {})
        dim = p.get("dim")
        strong: list[tuple[float, Line, Quantity]] = []
        weak: list[tuple[float, Line, Quantity]] = []
        for l in self.lines:
            for q in self.qty[l.idx]:
                txt = self.clean[l.idx]
                if q.dim != dim or _is_context_quantity(txt, q):
                    continue
                if "min_value" in p and q.value < p["min_value"]:
                    continue
                if "max_value" in p and q.value > p["max_value"]:
                    continue
                key, _ = _find_label(txt, q, self.lex)
                if key == req.parameter:
                    strong.append((1.0, l, q))
                elif key is None:
                    sim = self._label_sim(req, l)
                    weak.append((sim, l, q))
        if strong:
            cands = strong
            match_conf = 0.92
        else:
            # a single unlabeled quantity of the right dimension, or a good label similarity
            weak.sort(key=lambda t: -t[0])
            cands = [w for w in weak if w[0] >= 0.75] or (weak if len(weak) == 1 else [])
            match_conf = 0.62
        if not cands:
            return ComplianceItem(requirement=req, status=S.MISSING,
                                  explanation=f"No value for '{req.label}' ({dim}) found in submittal.",
                                  confidence=conf(0.8, "No labeled quantity of matching dimension."))
        values = sorted({round(q.value, 6) for _, _, q in cands})
        _, line, q = cands[0]
        verdicts = {_compare(v, req.operator, req.value) for v in values}
        if len(values) > 1 and strong and len(verdicts) == 1:
            # every stated value passes (or every one fails): report the least favourable
            worst = min(cands, key=lambda t: t[2].value) if req.operator == ">=" else max(cands, key=lambda t: t[2].value)
            _, line, q = worst
        elif len(values) > 1 and strong:
            evs = [self.cite(l) for _, l, _ in cands[:4]]
            return ComplianceItem(requirement=req, status=S.NEEDS_REVIEW,
                                  found=", ".join(fmt_value(v, q.unit) for v in values),
                                  explanation=f"Submittal states conflicting values for {req.label}: "
                                              + ", ".join(fmt_value(v, q.unit) for v in values) + ".",
                                  evidence=evs, confidence=conf(0.5, "Internal inconsistency in submittal."))
        ok = _compare(q.value, req.operator, req.value)
        need = f"{req.operator} {fmt_value(req.value, req.unit)}"
        got = fmt_value(q.value, q.unit)
        if ok:
            return ComplianceItem(requirement=req, status=S.COMPLIES, found=got,
                                  explanation=f"Required {need}; submittal states {got}.",
                                  evidence=[self.cite(line)], confidence=conf(match_conf, "Labeled value compared in base units." if strong else "Value matched by label similarity only."))
        status = S.DEVIATES if strong else S.NEEDS_REVIEW
        return ComplianceItem(requirement=req, status=status, found=got,
                              explanation=f"Required {need}; submittal states {got}.",
                              evidence=[self.cite(line)], confidence=conf(match_conf, "Labeled value fails requirement." if strong else "Weak label match; verify."))

    def extract_cat(self, req: Requirement) -> ComplianceItem:
        p = self.lex[req.parameter]
        rx = re.compile(p["extract"], re.I)
        found: list[tuple[float, Line, str]] = []
        for l in self.lines:
            for m in rx.finditer(l.text):
                if req.parameter == "phase_wire":
                    val = f"{m.group(1)}-phase {m.group(2)}-wire"
                else:
                    val = (p.get("value_prefix", "") + "-".join(g for g in m.groups() if g)).upper()
                labeled = any(lab in l.text.lower() for lab in p["labels"])
                hedged = bool(OPTIONAL_CUE.search(l.text[m.end(): m.end() + 40]))
                found.append(((1.0 if labeled else 0.6) - (0.5 if hedged else 0), l, val))
        if not found:
            return ComplianceItem(requirement=req, status=S.MISSING, explanation=f"No {req.parameter.replace('_', ' ')} stated.",
                                  confidence=conf(0.8, "Pattern not present in submittal."))
        found.sort(key=lambda t: -t[0])
        score, line, val = found[0]
        want = req.values[0].upper()
        if p.get("compare") == "letters":
            ok = set(want) <= set(val.upper())
        else:
            ok = norm(val) == norm(want)
        if ok:
            return ComplianceItem(requirement=req, status=S.COMPLIES, found=val, explanation=f"Required {want}; submittal states {val}.",
                                  evidence=[self.cite(line)], confidence=conf(0.9 if score >= 1 else 0.7, "Pattern match."))
        missing = "".join(sorted(set(want) - set(val.upper()))) if p.get("compare") == "letters" else ""
        extra = f" (missing function(s): {missing})" if missing else ""
        return ComplianceItem(requirement=req, status=S.DEVIATES if score >= 1 else S.NEEDS_REVIEW, found=val,
                              explanation=f"Required {want}; submittal states {val}{extra}.",
                              evidence=[self.cite(line)], confidence=conf(0.88 if score >= 1 else 0.6, "Pattern match on labeled line." if score >= 1 else "Unlabeled line."))

    def group(self, req: Requirement) -> ComplianceItem:
        g = self.groups[req.parameter]
        want = req.values[0]
        label_words = [w for w in _words(req.label) if len(w) > 2]
        best: Optional[tuple[float, Line, list[str]]] = None
        for l in self.lines:
            low = l.text.lower()
            offered = []
            for canon, syns in g["values"].items():
                for s in syns:
                    m = re.search(r"(?<![a-z0-9])" + s + r"(?![a-z0-9])", low)
                    if m:
                        offered.append((m.start(), canon))
                        break
            if not offered:
                continue
            subj = any(re.search(r"(?<![a-z])" + re.escape(s) + r"(?![a-z])", low) for s in g["subject"])
            lab = sum(1 for w in label_words if w in low) / max(1, len(label_words))
            score = (0.5 if subj else 0.0) + 0.5 * lab
            if subj and score > 0:
                lieu = LIEU.search(low)
                vals = [c for pos, c in sorted(offered) if not (lieu and pos > lieu.start())] if lieu else [c for _, c in sorted(offered)]
                if best is None or score > best[0]:
                    best = (score, l, vals)
        if best is None:
            return ComplianceItem(requirement=req, status=S.MISSING, explanation=f"No {req.parameter.replace('_', ' ')} stated for {req.label}.",
                                  confidence=conf(0.75, "No line names a value from this group near the subject."))
        score, line, vals = best
        c = 0.9 if score >= 0.75 else 0.7
        if want in vals and len(set(vals)) == 1:
            return ComplianceItem(requirement=req, status=S.COMPLIES, found=want, explanation=f"Required {want}; submittal states {want}.",
                                  evidence=[self.cite(line)], confidence=conf(c, "Value matched on subject line."))
        if want in vals:
            return ComplianceItem(requirement=req, status=S.NEEDS_REVIEW, found=", ".join(vals),
                                  explanation=f"Line mentions several options ({', '.join(vals)}); confirm which is offered.",
                                  evidence=[self.cite(line)], confidence=conf(0.55, "Ambiguous line."))
        hedged = bool(OPTIONAL_CUE.search(line.text))
        return ComplianceItem(requirement=req, status=S.NEEDS_REVIEW if hedged or score < 0.5 else S.DEVIATES, found=", ".join(vals),
                              explanation=f"Required {want}; submittal offers {', '.join(vals)}.",
                              evidence=[self.cite(line)], confidence=conf(c, "Different value from same group on subject line."))

    def presence(self, req: Requirement) -> ComplianceItem:
        terms = list(dict.fromkeys(w for w in _words(req.values[0]) if not re.match(r"^\d", w)))
        if not terms:
            return ComplianceItem(requirement=req, status=S.NEEDS_REVIEW, explanation="Requirement has no checkable terms.",
                                  confidence=conf(0.3, "Empty key-term set."))
        best = (0.0, None)
        for i, l in enumerate(self.lines):
            window = " ".join(x.text for x in self.lines[i:i + 2]).lower()
            hit = sum(1 for t in terms if t in window) / len(terms)
            if hit > best[0]:
                pair = self.lines[i:i + 2]
                best = (hit, max(pair, key=lambda x: sum(1 for t in terms if t in x.text.lower())))
        frac, line = best
        if frac >= 0.6 and line is not None:
            hedged = bool(OPTIONAL_CUE.search(line.text))
            return ComplianceItem(requirement=req, status=S.NEEDS_REVIEW if hedged else S.COMPLIES, found=line.text.strip(),
                                  explanation=f"{frac:.0%} of key terms ({', '.join(terms)}) found together" + (" but stated as optional." if hedged else "."),
                                  evidence=[self.cite(line)], confidence=conf(0.55 + 0.4 * frac, "Key-term overlap."))
        if frac >= 0.3 and line is not None:
            return ComplianceItem(requirement=req, status=S.NEEDS_REVIEW, found=line.text.strip(),
                                  explanation=f"Only {frac:.0%} of key terms ({', '.join(terms)}) found; partial match.",
                                  evidence=[self.cite(line)], confidence=conf(0.45, "Partial key-term overlap."))
        return ComplianceItem(requirement=req, status=S.MISSING, explanation=f"Not addressed (key terms: {', '.join(terms)}).",
                              confidence=conf(0.7, "Key terms absent."))

    def check(self, req: Requirement) -> ComplianceItem:
        if req.kind == ReqKind.STANDARD:
            return self.standard(req)
        if req.kind == ReqKind.NUMERIC:
            return self.numeric(req)
        if req.kind == ReqKind.CATEGORICAL and req.parameter in self.lex and self.lex[req.parameter].get("extract"):
            return self.extract_cat(req)
        if req.kind == ReqKind.CATEGORICAL and req.parameter in self.groups:
            return self.group(req)
        return self.presence(req)


def _compare(found: float, op: str, want: Optional[float]) -> bool:
    if want is None:
        return False
    tol = max(abs(want) * 0.01, 1e-9)
    if op == ">=":
        return found >= want - tol
    if op == "<=":
        return found <= want + tol
    return abs(found - want) <= tol


def _action(items: list[ComplianceItem]) -> tuple[SubmittalAction, list[str]]:
    crit_dev = [i.requirement.req_id for i in items if i.status == S.DEVIATES and i.requirement.critical]
    crit_missing = [i for i in items if i.status == S.MISSING and i.requirement.critical]
    std_dev = [i for i in items if i.status == S.DEVIATES and i.requirement.kind == ReqKind.STANDARD]
    other = [i for i in items if i.status in (S.DEVIATES, S.MISSING) and not i.requirement.critical]
    if std_dev or len(crit_dev) >= 3:
        return SubmittalAction.REJECTED, crit_dev
    if crit_dev or crit_missing:
        return SubmittalAction.REVISE_AND_RESUBMIT, crit_dev
    if other:
        return SubmittalAction.APPROVED_AS_NOTED, crit_dev
    return SubmittalAction.APPROVED, crit_dev


def check_compliance(spec: DocumentRef | str | Document | RequirementSet,
                     submittal: DocumentRef | str | Document) -> ComplianceReport:
    run = Run("compliance")
    rs = spec if isinstance(spec, RequirementSet) else extract_requirements(spec)
    sub = submittal if isinstance(submittal, Document) else load_document(submittal)
    ck = Checker(sub)
    items = [ck.check(r) for r in rs.requirements]
    counts = {s.value: sum(1 for i in items if i.status == s) for s in S}
    action, crit = _action(items)
    hr = HumanReview()
    nr = [i.requirement.req_id for i in items if i.status == S.NEEDS_REVIEW]
    if nr:
        hr.add(f"{len(nr)} requirement(s) need a reviewer's judgement: {', '.join(nr)}.")
    if action in (SubmittalAction.REJECTED, SubmittalAction.REVISE_AND_RESUBMIT):
        hr.add(f"Recommended action {action.value}: Engineer of Record must confirm before returning submittal.")
    if rs.human_review.required:
        hr.reasons.extend(f"[requirements] {r}" for r in rs.human_review.reasons)
        hr.required = True
    avg = sum(i.confidence.score for i in items) / max(1, len(items))
    score = avg * (1 - 0.04 * len(nr)) * (rs.confidence.score ** 0.5)
    return ComplianceReport(
        meta=run.meta(), spec_doc=rs.spec_doc, submittal_doc=sub.doc_id, items=items, counts=counts,
        critical_deviations=crit, recommended_action=action,
        confidence=conf(score, f"Mean item confidence {avg:.2f}; {len(nr)} item(s) need review; requirement extraction confidence {rs.confidence.score:.2f}."),
        human_review=hr)
