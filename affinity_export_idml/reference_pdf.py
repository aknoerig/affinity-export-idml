"""Information that the Affinity SDK does not expose, recovered from a PDF export of the same document.

- paragraph rules (lines drawn by paragraph decorations, e.g. table rules)
- hyperlinks (page targets and URLs)
- the exact first baseline of every text line

Needs PyMuPDF (`pip install pymupdf`).
"""


def _open(pdf):
    import pymupdf as fitz  # PyMuPDF
    return fitz, fitz.open(pdf)


def extra_lines(pdf, spreads, page_width):
    """Straight stroked lines in the PDF that are not objects in the dump (e.g. paragraph rules).

    Returns {page: [((x0, y0, x1, y1), "#rrggbb", weight), ...]} in points.
    Lines inside placed PDFs are ignored – those belong to the placed graphic.
    """
    fitz, doc = _open(pdf)
    out = {}
    for pno, page in enumerate(doc):
        items = spreads.get(str(pno + 1)) or []
        sc = page_width / page.rect.width
        known = [it["box"] for it in items if it["t"] in ("PolyCurveNode", "ShapeNode")]
        placed = [it["box"] for it in items if it["t"] == "EmbeddedDocumentNode"]
        lines = []
        for d in page.get_drawings():
            if d.get("color") is None or not d.get("width"):
                continue
            for item in d["items"]:
                if item[0] != "l":
                    continue
                x0, y0, x1, y1 = item[1].x * sc, item[1].y * sc, item[2].x * sc, item[2].y * sc
                if not (abs(y0 - y1) < .5 or abs(x0 - x1) < .5):
                    continue
                bx = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
                if any(abs(bx[0] - k[0]) < 2 and abs(bx[2] - k[2]) < 2 and abs(bx[1] - k[1]) < 2 and abs(bx[3] - k[3]) < 2 for k in known):
                    continue
                if any(f[0] - 1 <= bx[0] and bx[2] <= f[2] + 1 and f[1] - 1 <= bx[1] and bx[3] <= f[3] + 1 for f in placed):
                    continue
                color = "#%02x%02x%02x" % tuple(round(v * 255) for v in d["color"][:3])
                lines.append((bx, color, d["width"] * sc))
        if lines:
            out[str(pno + 1)] = lines
    return out


def links(pdf, page_width):
    """Hyperlinks: {page: [((x0, y0, x1, y1), "page"|"url", target), ...]}; page targets are 1-based."""
    fitz, doc = _open(pdf)
    out = {}
    for pno, page in enumerate(doc):
        sc = page_width / page.rect.width
        for link in page.get_links():
            r = link["from"]
            rect = (r.x0 * sc, r.y0 * sc, r.x1 * sc, r.y1 * sc)
            if rect[2] - rect[0] < 1 or rect[3] - rect[1] < 1:
                continue  # Affinity writes empty duplicate link areas
            if link.get("kind") == fitz.LINK_GOTO:
                out.setdefault(str(pno + 1), []).append((rect, "page", link["page"] + 1))
            elif link.get("uri"):
                out.setdefault(str(pno + 1), []).append((rect, "url", link["uri"]))
    return out


def text_lines(pdf, page_width):
    """Horizontal text lines: {page: [(text without spaces, lower case; x; baseline y; size), ...]}."""
    _, doc = _open(pdf)
    out = {}
    for pno, page in enumerate(doc):
        sc = page_width / page.rect.width
        lst = out.setdefault(str(pno + 1), [])
        for block in page.get_text("dict")["blocks"]:
            for ln in block.get("lines", []):
                if abs(ln["dir"][1]) > 1e-3:
                    continue
                txt = "".join(sp["text"] for sp in ln["spans"])
                if not txt.strip():
                    continue
                sp0 = ln["spans"][0]
                lst.append(("".join(txt.split()).lower(), sp0["origin"][0] * sc, sp0["origin"][1] * sc, sp0["size"] * sc))
    return out
