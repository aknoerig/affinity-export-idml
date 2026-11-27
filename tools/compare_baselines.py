#!/usr/bin/env python3
"""Compare the position of every text line in two PDFs, grouped by font and size.

    python tools/compare_baselines.py affinity.pdf other.pdf

Lines are matched by text (case-insensitive) and size. Prints, per font and size, how far the lines
in B are from those in A (dx, dy in points; positive dy = lower in B). Needs PyMuPDF.
"""
import collections
import sys

import pymupdf as fitz  # PyMuPDF


def lines(page):
    out = {}
    for block in page.get_text("dict")["blocks"]:
        for ln in block.get("lines", []):
            for sp in ln["spans"]:
                t = sp["text"].strip().lower()
                if len(t) >= 2:
                    out.setdefault((t, round(sp["size"], 1)), []).append((sp["origin"][0], sp["origin"][1], sp["font"].split("+")[-1]))
    return out


def main(a_path, b_path, tolerance=0.3):
    a, b = fitz.open(a_path), fitz.open(b_path)
    stats = collections.defaultdict(collections.Counter)
    for i in range(min(len(a), len(b))):
        la, lb = lines(a[i]), lines(b[i])
        for key, va in la.items():
            vb = lb.get(key)
            if not vb or len(va) != len(vb):
                continue
            for (xa, ya, font), (xb, yb, _) in zip(sorted(va), sorted(vb)):
                stats[(font, key[1])][(round(xb - xa, 1), round(yb - ya, 1))] += 1
    bad = 0
    for (font, size), c in sorted(stats.items()):
        off = {k: v for k, v in c.items() if abs(k[0]) > tolerance or abs(k[1]) > tolerance}
        print("%-32s %6.1f pt  %4d lines  %s" % (font, size, sum(c.values()), "ok" if not off else "offset (dx, dy): %s" % dict(off)))
        bad += sum(off.values())
    print("lines off by more than %.1f pt: %d" % (tolerance, bad))
    return bad


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
