"""Build web/demo-index.json: the text of every document in docs/, for the offline demo mode of the web UI.

The offline demo runs entirely in the browser (no AWS account, no cost). It searches this file with the same
keyword search the Lambda uses as its fallback, filtered by the demo user's groups.

python make_demo_index.py
"""

import json
import pathlib

HERE = pathlib.Path(__file__).resolve().parent
DOCS = HERE.parent / "docs"
SOURCES = HERE / "doc-sources"
OUT = HERE / "web" / "demo-index.json"


def xlsx_text(path):
    """Same flattening as deploy.py: table rows become "Column: value; ...", single cells stay plain."""
    from openpyxl import load_workbook

    wb = load_workbook(str(path), read_only=True, data_only=True)
    out = []
    for ws in wb.worksheets:
        header = None
        for row in ws.iter_rows(values_only=True):
            cells = ["" if v is None else str(v).strip() for v in row]
            filled = [c for c in cells if c]
            if not filled:
                continue
            if len(filled) == 1:
                out.append(filled[0])
            elif header is None:
                header = cells
            else:
                out.append("; ".join(f"{header[i] or f'Column {i + 1}'}: {c}" for i, c in enumerate(cells) if c and i < len(header)))
    return "\n".join(out)


def pdf_text(path):
    from pypdf import PdfReader

    text = "\n".join(p.extract_text(extraction_mode="layout") for p in PdfReader(str(path)).pages)
    return "\n".join(" | ".join(c.strip() for c in ln.split("  ") if c.strip()) for ln in text.splitlines() if ln.strip())


def doc_text(f):
    if f.suffix == ".md":
        return f.read_text(encoding="utf-8")
    src = SOURCES / f"{f.stem}.md"  # the Markdown the PDF/XLSX was generated from is the cleanest text
    if src.exists():
        return src.read_text(encoding="utf-8")
    return pdf_text(f) if f.suffix == ".pdf" else xlsx_text(f)


def main():
    docs = []
    for meta in sorted(DOCS.glob("*.metadata.json")):
        f = DOCS / meta.name[: -len(".metadata.json")]
        a = json.loads(meta.read_text(encoding="utf-8"))["metadataAttributes"]
        docs.append({"key": f.name, "title": a["title"], "group": a["access_group"], "text": doc_text(f)})
        print(f"{f.name}: {len(docs[-1]['text'])} chars ({a['access_group']})")
    OUT.write_text(json.dumps({"docs": docs}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Wrote {OUT.relative_to(HERE.parent)} ({len(docs)} documents)")


if __name__ == "__main__":
    main()
