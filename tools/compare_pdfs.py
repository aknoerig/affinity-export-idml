#!/usr/bin/env python3
"""Compare two PDFs page by page: hyperlinks, text and pixels.

Typical use: the PDF exported from Affinity against the PDF exported from the layout app after
importing the IDML.

    python tools/compare_pdfs.py affinity.pdf other.pdf [out_dir]

With out_dir, per-page renderings (A*.png, B*.png) and difference masks (diff*.png) are written.
Needs PyMuPDF and Pillow.
"""
import difflib
import os
import sys
from collections import Counter

import pymupdf as fitz  # PyMuPDF
from PIL import Image, ImageChops, ImageStat


def links(doc):
    out = Counter()
    for i, page in enumerate(doc):
        for link in page.get_links():
            if link["from"].width < 1 or link["from"].height < 1:
                continue  # empty link areas (Affinity writes such duplicates)
            target = link.get("page", -1) + 1 if link.get("kind") == fitz.LINK_GOTO else link.get("uri")
            out[(i + 1, target)] += 1
    return out


def render(page, dpi):
    pix = page.get_pixmap(dpi=dpi)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def main(a_path, b_path, out_dir=None, dpi=36, threshold=40):
    a, b = fitz.open(a_path), fitz.open(b_path)
    print("pages:", len(a), len(b))
    la, lb = links(a), links(b)
    print("links: %d / %d" % (sum(la.values()), sum(lb.values())))
    print("  only in A:", sorted((la - lb).elements(), key=str))
    print("  only in B:", sorted((lb - la).elements(), key=str))
    for i in range(min(len(a), len(b))):
        ta, tb = a[i].get_text().split(), b[i].get_text().split()
        if [w.lower() for w in ta] != [w.lower() for w in tb]:  # case differs when one app bakes in all caps
            d = [x for x in difflib.ndiff(ta, tb) if x[0] in "+-"]
            print("text differs on page %d:" % (i + 1), d[:12])
    print("page, mean difference (0-255), % pixels clearly different:")
    for i in range(min(len(a), len(b))):
        ia = render(a[i], dpi)
        ib = render(b[i], dpi).resize(ia.size)
        diff = ImageChops.difference(ia, ib).convert("L")
        px = list(diff.get_flattened_data()) if hasattr(diff, "get_flattened_data") else list(diff.getdata())
        big = sum(1 for v in px if v > threshold) / len(px) * 100
        print("  %3d  %6.2f  %6.2f" % (i + 1, ImageStat.Stat(diff).mean[0], big))
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
            diff.point(lambda v: 255 if v > threshold else 0).save(os.path.join(out_dir, "diff%02d.png" % (i + 1)))
            ia.save(os.path.join(out_dir, "A%02d.png" % (i + 1)))
            ib.save(os.path.join(out_dir, "B%02d.png" % (i + 1)))


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    main(*sys.argv[1:4])
