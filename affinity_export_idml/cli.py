"""Command line interface: affinity-export-idml {dump,pdf,idml,export} ..."""
import argparse
import json
import os
import sys

from . import __version__
from .affinity import AffinityError, dump, export_pdf
from .idml import Writer


def _json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _add_document(p):
    p.add_argument("--document", "-d", metavar="NAME",
                   help="pick one of several open Affinity documents by part of its file name (default: the front document)")


def _add_idml_options(p):
    p.add_argument("--search", "-s", metavar="DIR", action="append", default=[],
                   help="folder searched for linked images and PDFs by file name (repeatable; first match wins)")
    p.add_argument("--images", metavar="MAP.json",
                   help='{"frame name or embedded file name": "path"} – for images without a file name or with ambiguous names')
    p.add_argument("--colors", metavar="MAP.json", help='{"#rrggbb": "swatch name"}')
    p.add_argument("--text-links", metavar="MAP.json", help='{"text": "url"} – hyperlink every occurrence (e.g. phone, e-mail)')
    p.add_argument("--reference-pdf", metavar="PDF",
                   help="PDF export of the same document (see the `pdf` command): adds paragraph rules, hyperlinks and exact first baselines")
    p.add_argument("--title", help="document title (default: output file name)")


def _report(out, r):
    print("%s: %d pages, %d text frames, %d paragraph styles, %d colours, %d links"
          % (out, r["pages"], r["stories"], r["styles"], r["colors"], r["links"]))
    for w in r["warnings"]:
        print("  warning:", w)
    for page, frame, path in r["missing"]:
        print("  image not found: page %s, frame %r, file %r" % (page, frame, path))


def _write_idml(dump_data, out, a):
    w = Writer(dump_data, search=a.search, images=_json(a.images) if a.images else None, colors=_json(a.colors) if a.colors else None,
               title=a.title, reference_pdf=a.reference_pdf, text_links=_json(a.text_links) if a.text_links else None)
    _report(out, w.build(out))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="affinity-export-idml", description="Export Affinity (by Canva) documents to IDML via Affinity's MCP server.")
    ap.add_argument("--version", action="version", version="%(prog)s " + __version__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("dump", help="read an open Affinity document into a JSON file")
    p.add_argument("out", help="dump file (.json)")
    _add_document(p)

    p = sub.add_parser("pdf", help="let Affinity export the document as PDF (reference for --reference-pdf and for checking)")
    p.add_argument("out", help="PDF file")
    _add_document(p)

    p = sub.add_parser("idml", help="build an IDML package from a dump")
    p.add_argument("dump", help="dump file from `dump`")
    p.add_argument("out", help="IDML file")
    _add_idml_options(p)

    p = sub.add_parser("export", help="dump + idml in one go (the dump is kept next to the output)")
    p.add_argument("out", help="IDML file")
    _add_document(p)
    _add_idml_options(p)

    a = ap.parse_args(argv)
    try:
        if a.cmd == "dump":
            d = dump(a.out, a.document)
            print("%s: %d pages (%s)" % (a.out, len(d["spreads"]), os.path.basename(d["meta"].get("path", ""))))
        elif a.cmd == "pdf":
            print(export_pdf(a.out, a.document))
        elif a.cmd == "idml":
            _write_idml(_json(a.dump), a.out, a)
        elif a.cmd == "export":
            dump_path = os.path.splitext(a.out)[0] + ".affinity.json"
            _write_idml(dump(dump_path, a.document), a.out, a)
    except AffinityError as e:
        print("error:", e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
