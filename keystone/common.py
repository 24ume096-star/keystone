"""Shared helpers: knowledge loading, run metadata, grounding checks."""
from __future__ import annotations

import time
import uuid
from functools import lru_cache
from pathlib import Path

import yaml
from rapidfuzz import fuzz

from .docs import Document, norm
from .schemas import AgentMeta, Citation, Confidence
from .units import numbers_in

import os

KNOWLEDGE = Path(__file__).parent / "knowledge"


def repo_root() -> Path:
    """Where data/ lives: $KEYSTONE_HOME, else the source checkout, else the current directory."""
    env = os.getenv("KEYSTONE_HOME")
    if env:
        return Path(env)
    src = Path(__file__).resolve().parents[1]
    return src if (src / "data").exists() else Path.cwd()


@lru_cache(maxsize=None)
def knowledge(name: str) -> dict:
    return yaml.safe_load((KNOWLEDGE / f"{name}.yaml").read_text())


class Run:
    """Times an agent run and builds its AgentMeta."""

    def __init__(self, agent: str):
        self.agent = agent
        self.run_id = f"{agent}-{uuid.uuid4().hex[:10]}"
        self.t0 = time.perf_counter()
        self.warnings: list[str] = []
        self.models = []

    def meta(self) -> AgentMeta:
        return AgentMeta(agent=self.agent, run_id=self.run_id,
                         duration_ms=int((time.perf_counter() - self.t0) * 1000),
                         warnings=self.warnings, models=self.models)


def clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def conf(score: float, rationale: str) -> Confidence:
    return Confidence(score=round(clamp(score), 3), rationale=rationale)


# --------------------------------------------------------------------------- grounding
def verify_citation(c: Citation, doc: Document, threshold: float = 92.0) -> bool:
    """True if c.quote really appears in doc (near the cited lines when given).

    Exact normalized substring first; otherwise fuzzy partial match >= threshold to
    tolerate PDF hyphenation and line wraps. Anything an LLM proposes must pass this."""
    q = norm(c.quote)
    if not q:
        return False
    lines = doc.lines
    if c.page is not None and c.line_start is not None:
        window = [l for l in lines if l.page == c.page and (c.line_start - 2) <= l.line_no <= ((c.line_end or c.line_start) + 2)]
    else:
        window = lines
    nums = numbers_in(q)

    def fuzzy_ok(h: str) -> bool:
        # tolerate wraps/hyphenation, but every number in the quote must appear verbatim:
        # '120 days' must never verify against '60 days'
        return len(q) >= 12 and fuzz.partial_ratio(q, h) >= threshold and nums <= numbers_in(h)

    hay = norm(" ".join(l.text for l in window))
    if q in hay or fuzzy_ok(hay):
        return True
    if window is not lines:  # line numbers may be off; try the whole doc
        whole = norm(doc.text.replace("\n", " "))
        return q in whole or fuzzy_ok(whole)
    return False


def ground(citations: list[Citation], docs: dict[str, Document]) -> list[Citation]:
    """Mark citations verified/unverified. Returns only the verified ones."""
    ok = []
    for c in citations:
        d = docs.get(c.doc_id)
        c.verified = bool(d and verify_citation(c, d))
        if c.verified:
            ok.append(c)
    return ok
