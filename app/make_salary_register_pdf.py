"""Build docs/employee-salary-register-2026.pdf (one A4 page) and its metadata file."""

import json
import pathlib

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

DOCS = pathlib.Path(__file__).resolve().parent.parent / "docs"
NAME = "employee-salary-register-2026.pdf"
TITLE = "Employee Salary Register 2026 - CONFIDENTIAL"
FOOTER = "Sample data for the Innovation Challenge, not real Document Warehouse information."

ROWS = [
    ("Tomas (trainee)", "Trainee, Records Management", "Windhoek", "A", "7,200"),
    ("Maria K.", "Warehouse assistant", "Windhoek", "A", "8,900"),
    ("Petrus N.", "Scanning operator", "Walvis Bay", "B", "11,500"),
    ("Selma H.", "Driver", "Ongwediva", "B", "10,200"),
    ("Johannes T.", "Shift supervisor", "Windhoek", "C", "18,600"),
    ("Anna M.", "Sales consultant", "Windhoek", "C", "21,000"),
    ("Frieda S.", "M-Files consultant", "Windhoek", "D", "34,500"),
    ("David A.", "Branch manager", "Walvis Bay", "D", "39,000"),
]
NOTES = [
    "Salaries are paid on the 25th of each month.",
    "Tomas (trainee) completes probation on 28 February 2027 and moves to Grade A step 2 (N$7,800).",
    "The 2026 general increase of 6% is already included.",
]


def footer(canvas, _doc):
    canvas.saveState()
    canvas.setFont("Helvetica-Oblique", 8)
    canvas.setFillColor(colors.grey)
    canvas.drawCentredString(A4[0] / 2, 12 * mm, FOOTER)
    canvas.restoreState()


def main():
    ss = getSampleStyleSheet()
    out = DOCS / NAME
    doc = SimpleDocTemplate(
        str(out),
        pagesize=A4,
        title=TITLE,
        author="Human Resources",
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=20 * mm,
        bottomMargin=22 * mm,
    )
    table = Table(
        [("Employee", "Role", "Branch", "Grade", "Monthly salary (N$)")] + ROWS,
        colWidths=[34 * mm, 55 * mm, 26 * mm, 16 * mm, 36 * mm],
        repeatRows=1,
    )
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0b5d6b")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 10),
                ("ALIGN", (3, 1), (3, -1), "CENTER"),
                ("ALIGN", (4, 1), (4, -1), "RIGHT"),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f2f6f7")]),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#c9d3d6")),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    story = [
        Paragraph(TITLE, ss["Title"]),
        Paragraph("Owner: Human Resources. Restricted to HR.", ss["Normal"]),
        Spacer(1, 8 * mm),
        table,
        Spacer(1, 8 * mm),
        Paragraph("Notes", ss["Heading3"]),
    ] + [Paragraph(f"- {n}", ss["Normal"]) for n in NOTES]
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    meta = {"metadataAttributes": {"allowed_groups": ["hr"], "title": TITLE, "access_group": "hr"}}
    (DOCS / f"{NAME}.metadata.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {out} and {NAME}.metadata.json")


if __name__ == "__main__":
    main()
