"""Build the PDF and Excel documents in docs/ from the Markdown sources in doc-sources/.

    python make_docs.py

Writes docs/<name>.<pdf|xlsx> and its .metadata.json, and removes any docs/<name>.md it replaces.
The salary register PDF is built by make_salary_register_pdf.py.
"""

import json
import pathlib
import re
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

HERE = pathlib.Path(__file__).resolve().parent
SRC = HERE / "doc-sources"
DOCS = HERE.parent / "docs"
LOGO = HERE / "web" / "logo-mark.png"
FOOTER = "Sample data for the Innovation Challenge, not real Document Warehouse information"
RED = "#9b1c2c"

# name -> (format, access_group); the title is the source's first "# " heading.
DOCS_SPEC = {
    # formal or signed documents
    "board-minutes-oct-2026": ("pdf", "executive"),
    "information-security-policy": ("pdf", "all-staff"),
    "employee-handbook": ("pdf", "all-staff"),
    "disciplinary-procedure": ("pdf", "hr"),
    "erongo-clinic-storage-agreement": ("pdf", "client-erongo-clinic"),
    "kalahari-bank-loan-file-retention": ("pdf", "client-kalahari-bank"),
    # tables and lists
    "internal-price-list-2026": ("xlsx", "sales"),
    "salary-bands-2026": ("xlsx", "hr"),
    "fy2026-financial-summary": ("xlsx", "executive"),
    "kalahari-bank-box-index": ("xlsx", "client-kalahari-bank"),
    "erongo-clinic-box-inventory": ("xlsx", "client-erongo-clinic"),
    "operations-box-retrieval-log-2026-11": ("xlsx", "operations"),
}


def parse(md):
    """Parse the Markdown subset we use into (title, [("h"|"p"|"li", text) or ("table", rows)])."""
    title, blocks, table = "", [], None
    for line in md.splitlines():
        s = line.strip()
        if s.startswith("|"):
            cells = [c.strip() for c in s.strip("|").split("|")]
            if all(re.fullmatch(r":?-+:?", c) for c in cells):
                continue
            if table is None:
                table = []
                blocks.append(("table", table))
            table.append(cells)
            continue
        table = None
        if not s or s == "---" or s.startswith("_Sample data"):
            continue
        if s.startswith("# ") and not title:
            title = s[2:].strip()
        elif s.startswith("#"):
            blocks.append(("h", s.lstrip("#").strip()))
        elif re.match(r"^(\d+\.|-)\s", s):
            blocks.append(("li", s))
        else:
            blocks.append(("p", s))
    return title, blocks


def _inline(text):
    """Escape for reportlab, keeping **bold**."""
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escape(text))


def _plain(text):
    return text.replace("**", "")


def build_pdf(name, title, blocks):
    ss = getSampleStyleSheet()
    body = ParagraphStyle("body", parent=ss["Normal"], fontSize=10.5, leading=15)
    li = ParagraphStyle("li", parent=body, leftIndent=12, firstLineIndent=-10, spaceAfter=3)
    h = ParagraphStyle("h", parent=ss["Heading3"], textColor=colors.HexColor(RED), spaceBefore=8)
    ttl = ParagraphStyle("ttl", parent=ss["Title"], fontSize=17, leading=21, alignment=0, spaceAfter=4)
    cell = ParagraphStyle("cell", parent=body, fontSize=9.5, leading=12.5)

    def page(canvas, doc):
        canvas.saveState()
        w, hgt = A4
        if LOGO.exists():
            canvas.drawImage(str(LOGO), 18 * mm, hgt - 24 * mm, width=11 * mm, height=11 * mm, mask="auto")
        canvas.setFont("Helvetica-Bold", 12)
        canvas.setFillColor(colors.HexColor(RED))
        canvas.drawString(32 * mm, hgt - 17 * mm, "The Document Warehouse (Namibia)")
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(colors.grey)
        canvas.drawString(
            32 * mm,
            hgt - 21.5 * mm,
            "106 Hans-Dietrich Genscher Street, Khomasdal, Windhoek  |  Ongwediva  |  Walvis Bay",
        )
        canvas.setStrokeColor(colors.HexColor(RED))
        canvas.setLineWidth(1.2)
        canvas.line(18 * mm, hgt - 27 * mm, w - 18 * mm, hgt - 27 * mm)
        canvas.setFont("Helvetica-Oblique", 8)
        canvas.drawCentredString(w / 2, 12 * mm, FOOTER)
        canvas.drawRightString(w - 18 * mm, 12 * mm, f"Page {doc.page}")
        canvas.restoreState()

    out = DOCS / f"{name}.pdf"
    doc = SimpleDocTemplate(
        str(out),
        pagesize=A4,
        title=title,
        author="The Document Warehouse (Namibia)",
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=34 * mm,
        bottomMargin=22 * mm,
    )
    story = [Paragraph(_inline(title), ttl), Spacer(1, 3 * mm)]
    for kind, val in blocks:
        if kind == "h":
            story.append(Paragraph(_inline(val), h))
        elif kind == "li":
            story.append(Paragraph(_inline(val), li))
        elif kind == "p":
            story.append(Paragraph(_inline(val), body))
            story.append(Spacer(1, 2 * mm))
        elif kind == "table":
            data = [[Paragraph(_inline(c), cell) for c in r] for r in val]
            t = Table(
                data, repeatRows=1, hAlign="LEFT", colWidths=[(A4[0] - 36 * mm) / len(val[0])] * len(val[0])
            )
            t.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f4e3e5")),
                        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#faf6f6")]),
                        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#d9c7c9")),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("TOPPADDING", (0, 0), (-1, -1), 4),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                    ]
                )
            )
            story += [Spacer(1, 2 * mm), t, Spacer(1, 4 * mm)]
    doc.build(story, onFirstPage=page, onLaterPages=page)
    return out


def build_xlsx(name, title, blocks):
    wb = Workbook()
    ws = wb.active
    ws.title = re.sub(r"[^A-Za-z0-9 ]", "", title)[:31].strip() or "Sheet1"
    ncols = max([len(v[0]) for k, v in blocks if k == "table"] + [2])
    widths = [10] * ncols
    thin = Side(style="thin", color="D9C7C9")
    r = 1
    ws.cell(r, 1, title).font = Font(bold=True, size=14, color="9B1C2C")
    r += 1
    for kind, val in blocks:
        if kind == "table":
            r += 1
            for i, row in enumerate(val):
                for j, v in enumerate(row):
                    c = ws.cell(r, j + 1, _plain(v))
                    c.alignment = Alignment(vertical="top", wrap_text=True)
                    c.border = Border(top=thin, bottom=thin, left=thin, right=thin)
                    widths[j] = min(max(widths[j], len(_plain(v)) + 2), 48)
                    if i == 0:
                        c.font = Font(bold=True, color="FFFFFF")
                        c.fill = PatternFill("solid", fgColor="9B1C2C")
                if i == 0:
                    ws.freeze_panes = ws.cell(r + 1, 1)
                r += 1
            r += 1
        else:
            text = _plain(val)
            c = ws.cell(r, 1, text)
            if kind == "h":
                c.font = Font(bold=True)
            r += 1
    r += 1
    ws.cell(r, 1, FOOTER + ".").font = Font(italic=True, size=9, color="808080")
    for j, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(j)].width = w
    wb.properties.title, wb.properties.creator = title, "The Document Warehouse (Namibia)"
    out = DOCS / f"{name}.xlsx"
    wb.save(out)
    return out


def main():
    for name, (fmt, group) in DOCS_SPEC.items():
        title, blocks = parse((SRC / f"{name}.md").read_text(encoding="utf-8"))
        out = (build_pdf if fmt == "pdf" else build_xlsx)(name, title, blocks)
        meta = {"metadataAttributes": {"allowed_groups": [group], "title": title, "access_group": group}}
        (DOCS / f"{out.name}.metadata.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        for old in (DOCS / f"{name}.md", DOCS / f"{name}.md.metadata.json"):
            if old.exists():
                old.unlink()
        print(f"{out.name:48} {group:22} {title}")


if __name__ == "__main__":
    main()
