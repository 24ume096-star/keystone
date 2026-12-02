"""Specialist 5 — Substitute / equivalence check.

When the specified product is late or unavailable, Amber (or a person) gathers candidate
product data sheets. This specialist decides, requirement by requirement, whether each
candidate is a true equivalent, and ranks them. It never names products that are not in
the candidate documents: product names are quoted from the documents themselves.
"""
from __future__ import annotations

import re

from ..common import Run, conf
from ..docs import Document, load_document
from ..schemas import (DocumentRef, HumanReview, RequirementSet, SubstituteCandidate, SubstituteReport,
                       SubstituteVerdict)
from .compliance import Checker, _action, check_compliance
from .requirements import extract_requirements

V = SubstituteVerdict
PRODUCT_RE = re.compile(r"^\s*(?:product|offering|model|equipment description|catalog(?:ue)? (?:no\.?|number))\s*[:\-]\s*(.+)$", re.I)


def _product(doc: Document):
    for l in doc.lines[:40]:
        m = PRODUCT_RE.match(l.text)
        if m:
            return m.group(1).strip(), doc.cite(l)
    return None, None


def check_substitutes(spec: DocumentRef | str | RequirementSet, candidates: list[DocumentRef | str | Document]) -> SubstituteReport:
    run = Run("substitutes")
    rs = spec if isinstance(spec, RequirementSet) else extract_requirements(spec)
    out: list[SubstituteCandidate] = []
    for c in candidates:
        doc = c if isinstance(c, Document) else load_document(c)
        rep = check_compliance(rs, doc)
        counts = rep.counts
        crit_gaps = [f"{i.requirement.req_id} {i.requirement.label}: {i.explanation}" for i in rep.items
                     if i.requirement.critical and i.status.value in ("DEVIATES", "MISSING")]
        notes = [f"{i.requirement.req_id} {i.requirement.label}: {i.explanation}" for i in rep.items
                 if not i.requirement.critical and i.status.value in ("DEVIATES", "MISSING", "NEEDS_REVIEW")]
        total = max(1, len(rep.items))
        known = total - counts.get("MISSING", 0) - counts.get("NEEDS_REVIEW", 0)
        crit_dev = [i for i in rep.items if i.requirement.critical and i.status.value == "DEVIATES"]
        if crit_dev:
            verdict = V.NOT_EQUIVALENT
        elif crit_gaps or known / total < 0.6:
            verdict = V.INSUFFICIENT_DATA
        elif notes:
            verdict = V.EQUIVALENT_WITH_NOTES
        else:
            verdict = V.EQUIVALENT
        score = (counts.get("COMPLIES", 0) - 3 * len(crit_gaps) - 0.5 * len(notes)) / total
        name, cite = _product(doc)
        out.append(SubstituteCandidate(doc_id=doc.doc_id, product=name, product_citation=cite, verdict=verdict, counts=counts,
                                       critical_gaps=crit_gaps, notes=notes, score=round(score, 3), compliance=rep))
    order = {V.EQUIVALENT: 0, V.EQUIVALENT_WITH_NOTES: 1, V.INSUFFICIENT_DATA: 2, V.NOT_EQUIVALENT: 3}
    out.sort(key=lambda c: (order[c.verdict], -c.score))
    best = out[0].doc_id if out and out[0].verdict in (V.EQUIVALENT, V.EQUIVALENT_WITH_NOTES) else None
    hr = HumanReview()
    if best is None:
        hr.add("No candidate is equivalent on every critical requirement.")
    else:
        hr.add("Substitution requires Engineer of Record approval under the Division 01 substitution procedure.")
    for c in out:
        if c.verdict == V.INSUFFICIENT_DATA:
            hr.add(f"{c.doc_id}: data sheet too thin to judge; request full product data.")
    avg = sum(c.compliance.confidence.score for c in out) / max(1, len(out))
    return SubstituteReport(meta=run.meta(), spec_doc=rs.spec_doc, candidates=out, best=best,
                            confidence=conf(avg, f"Mean compliance confidence across {len(out)} candidates."), human_review=hr)
