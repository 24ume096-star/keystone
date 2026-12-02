"""Render the sample spec and one bid to PDF so the demo exercises real PDF parsing
(page/line citations come from the PDF text layer, not from the .txt source).

    python scripts/make_pdfs.py
"""
from __future__ import annotations

import textwrap
from pathlib import Path

from reportlab.lib.pagesizes import LETTER
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parents[1] / "data" / "sample" / "project_alpha"
FILES = ["spec_26_23_00.txt", "bids/apex_quote.txt"]


def render(src: Path, dst: Path, width_chars: int = 98, lines_per_page: int = 56) -> None:
    c = canvas.Canvas(str(dst), pagesize=LETTER)
    c.setTitle(src.stem)
    w, h = LETTER
    out_lines: list[str] = []
    for raw in src.read_text().splitlines():
        if not raw.strip():
            out_lines.append("")
            continue
        indent = len(raw) - len(raw.lstrip())
        wrapped = textwrap.wrap(raw.strip(), width=width_chars - indent - 3) or [""]
        out_lines.append(" " * indent + wrapped[0])
        out_lines += [" " * (indent + 3) + x for x in wrapped[1:]]
    for i in range(0, len(out_lines), lines_per_page):
        y = h - 54
        for line in out_lines[i:i + lines_per_page]:
            c.setFont("Helvetica-Bold" if line.isupper() and line.strip() else "Helvetica", 9.5)
            c.drawString(54, y, line)
            y -= 12.5
        c.setFont("Helvetica", 8)
        c.drawString(w / 2 - 20, 30, f"Page {i // lines_per_page + 1}")
        c.showPage()
    c.save()


def main() -> None:
    for f in FILES:
        src = ROOT / f
        dst = src.with_suffix(".pdf")
        render(src, dst)
        print("wrote", dst)


if __name__ == "__main__":
    main()
