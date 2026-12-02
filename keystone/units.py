"""Engineering quantity parsing and normalization (V, kV, A, kA/kAIC, Hz, kVA, kW, mm, in,
lb, kg, degC/degF, %, weeks/days, cycles). All values are converted to base units so a
spec saying '100 kA' and a data sheet saying '100,000 A' compare correctly."""
from __future__ import annotations

import re
from dataclasses import dataclass

# (regex for unit, dimension, base unit, factor or 'temp_f')
_UNITS: list[tuple[str, str, str, float | str]] = [
    (r"kA\s*IC|kAIC|kA\s*(?:rms\s*)?(?:sym(?:metrical)?\.?)?|kiloamps?", "current", "A", 1000.0),
    (r"MVA", "apparent_power", "VA", 1e6),
    (r"kVA", "apparent_power", "VA", 1e3),
    (r"VA\b", "apparent_power", "VA", 1.0),
    (r"MW", "power", "W", 1e6),
    (r"kW", "power", "W", 1e3),
    (r"kV(?:AC)?", "voltage", "V", 1000.0),
    (r"V(?:AC|ac|DC|dc)?\b|volts?\b", "voltage", "V", 1.0),
    (r"Hz|hertz", "frequency", "Hz", 1.0),
    (r"amperes?\b|amps?\b|AF\b|AT\b|A\b", "current", "A", 1.0),
    (r"mm\b|millimet(?:er|re)s?", "length", "mm", 1.0),
    (r"cm\b", "length", "mm", 10.0),
    (r"inch(?:es)?\b|in\.(?=\s|$)|in\b|\"", "length", "mm", 25.4),
    (r"f(?:ee)?t\b|foot\b", "length", "mm", 304.8),
    (r"kg\b|kilograms?", "mass", "kg", 1.0),
    (r"lbs?\.?\b|pounds?\b", "mass", "kg", 0.45359237),
    (r"(?:°|deg\.?\s*)C\b", "temperature", "C", 1.0),
    (r"(?:°|deg\.?\s*)F\b", "temperature", "C", "temp_f"),
    (r"%|percent", "percent", "%", 1.0),
    (r"weeks?\b|wks?\.?(?=\s|$|\b)", "time", "days", 7.0),
    (r"days?\b", "time", "days", 1.0),
    (r"months?\b", "time", "days", 30.4375),
    (r"years?\b|yrs?\b", "time", "days", 365.25),
    (r"cycles?\b", "cycles", "cycles", 1.0),
]

_NUM = r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?"
_Y_SUFFIX = r"(?:\s*Y\s*/\s*\d+(?:\.\d+)?)?"  # 480Y/277 V -> 480
_UNIT_ALT = "|".join(f"(?:{u[0]})" for u in _UNITS)
_QTY = re.compile(_NUM + _Y_SUFFIX + r"\s*-?\s*(" + _UNIT_ALT + r")", re.IGNORECASE)
_UNIT_RES = [(re.compile(r"^(?:" + u[0] + r")$", re.IGNORECASE), u) for u in _UNITS]

# Word numbers that show up in specs ("three years", "five (5) years").
_WORDNUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
            "nine": 9, "ten": 10, "twelve": 12, "eighteen": 18, "twenty-four": 24, "thirty": 30}


@dataclass
class Quantity:
    value: float  # base units
    unit: str  # base unit
    dim: str
    raw: str
    start: int
    end: int
    raw_number: str

    def fmt(self) -> str:
        return fmt_value(self.value, self.unit)


def _resolve(unit_text: str):
    ut = unit_text.strip()
    for rx, spec in _UNIT_RES:
        if rx.match(ut):
            return spec
    # tolerate trailing qualifiers ("kA symmetrical")
    for rx, spec in _UNIT_RES:
        if rx.match(ut.split()[0]):
            return spec
    return None


def parse_quantities(text: str) -> list[Quantity]:
    out: list[Quantity] = []
    for m in _QTY.finditer(text):
        whole, frac, unit_text = m.group(1), m.group(2) or "", m.group(3)
        spec = _resolve(unit_text)
        if spec is None:
            continue
        _, dim, base, factor = spec
        # '"' as inches only when directly attached to the number
        if unit_text.strip() == '"' and text[m.start(3) - 1: m.start(3)].isspace():
            continue
        num = float(whole.replace(",", "") + frac)
        val = (num - 32.0) * 5.0 / 9.0 if factor == "temp_f" else num * float(factor)
        out.append(Quantity(val, base, dim, m.group(0), m.start(), m.end(), whole + frac))
    # word numbers + time units ("three (3) years")
    for m in re.finditer(r"\b(" + "|".join(_WORDNUM) + r")\b(?:\s*\(\d+\))?\s+(years?|months?|weeks?|days?)", text, re.I):
        if any(q.start <= m.start() < q.end for q in out):
            continue
        spec = _resolve(m.group(2))
        if spec:
            n = _WORDNUM[m.group(1).lower()]
            out.append(Quantity(n * float(spec[3]), spec[2], spec[1], m.group(0), m.start(), m.end(), str(n)))
    # bare "65 C" / "104 F" only when the text is about temperature
    if re.search(r"temperat|ambient|\brise\b", text, re.I):
        for m in re.finditer(r"(?<![\w.])(\d{1,3}(?:\.\d+)?)\s*([CF])\b(?![\w-])", text):
            if any(q.start <= m.start() < q.end for q in out):
                continue
            v = float(m.group(1))
            v = (v - 32.0) * 5.0 / 9.0 if m.group(2) == "F" else v
            out.append(Quantity(v, "C", "temperature", m.group(0), m.start(), m.end(), m.group(1)))
    out.sort(key=lambda q: q.start)
    # "five (5) years" -> keep one
    dedup: list[Quantity] = []
    for q in out:
        if dedup and q.dim == dedup[-1].dim and abs(q.value - dedup[-1].value) < 1e-9 and q.start - dedup[-1].end < 12:
            continue
        dedup.append(q)
    return dedup


def fmt_value(value: float | None, unit: str | None) -> str:
    if value is None:
        return "n/a"
    if unit == "A" and value >= 1000 and value % 1000 == 0 and value >= 10000:
        return f"{value / 1000:g} kA"
    if unit == "V" and value >= 1000 and value % 100 == 0 and value > 1000:
        return f"{value / 1000:g} kV"
    if unit == "VA" and value >= 1000:
        return f"{value / 1000:g} kVA"
    if unit == "W" and value >= 1000:
        return f"{value / 1000:g} kW"
    if unit == "days":
        if value >= 360 and abs(value / 365.25 - round(value / 365.25)) < 0.01:
            return f"{round(value / 365.25)} years"
        if value >= 28 and abs(value / 30.4375 - round(value / 30.4375)) < 0.01:
            return f"{round(value / 30.4375)} months"
        if value % 7 == 0 and value >= 28:
            return f"{value / 7:g} weeks"
    return f"{value:g} {unit}".strip()


LEADER = re.compile(r"\s*\.{3,}\s*|\s*_{3,}\s*")


def clean_leaders(text: str) -> str:
    """'Short-time withstand ....... 100 kA' -> 'Short-time withstand: 100 kA' (table dot leaders)."""
    return LEADER.sub(": ", text)


def numbers_in(text: str) -> set[str]:
    """All numeric tokens in text, normalized (commas removed). Used to verify that any number an
    LLM reports actually appears in its cited quote."""
    return {m.group(0).replace(",", "") for m in re.finditer(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?", text)}


MONEY = re.compile(r"(?:USD\s*|US\$\s*|\$\s*)(\d{1,3}(?:,\d{3})+|\d+)(\.\d{1,2})?(?:\s*(k|K|M|million|mm)\b)?")


def parse_money(text: str) -> list[tuple[float, int, int, str]]:
    out = []
    for m in MONEY.finditer(text):
        v = float(m.group(1).replace(",", "") + (m.group(2) or ""))
        mult = (m.group(3) or "").lower()
        if mult == "k":
            v *= 1e3
        elif mult in ("m", "million", "mm"):
            v *= 1e6
        out.append((v, m.start(), m.end(), m.group(0)))
    return out
