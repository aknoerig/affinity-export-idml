# affinity-export-idml

Export [Affinity (by Canva)](https://www.affinity.studio) documents to **IDML**, the InDesign
interchange format, so you can continue in another layout application.

Affinity can *import* IDML but not export it. This tool reads an open Affinity document with a script
running inside Affinity – either from Affinity's own Script Editor or through its built-in MCP server –
and writes an IDML package with pages, layers, shapes, text with paragraph styles, colours, linked
images and hyperlinks.

It was built to move a set of multi-page brochures (26–47 pages each) from Affinity to
[DesignCraft](https://getartcraft.com/apps/designcraft), and checked page by page against PDF exports
from Affinity: every text line on the same baseline (±0.3 pt; rotated text within 1 pt), all hyperlinks present, pixel
differences below 0.5 % per page apart from photo resampling. InDesign itself has not been tested
yet – reports are welcome.

## How it works

```
Affinity ──> dump.js ──> document.json ──> IDML writer ──> document.idml
   │                                                ▲
   └──── PDF export (optional reference) ───────────┘  paragraph rules, hyperlinks, exact baselines
```

1. **dump** – a script runs inside Affinity (from its Script Editor, or sent through MCP) and writes the whole document structure as JSON
   (geometry in points, text as runs of character attributes, paragraph attributes, fills,
   strokes, gradients, image file names).
2. **idml** – the JSON is turned into an IDML package. Images and placed PDFs are *linked* to the
   original files, which are found by file name in the folders you give.
3. Optionally, a **PDF export** of the same document serves as reference for what the scripting
   interface does not expose (see [Limitations](#limitations)).

## Requirements

- Affinity (by Canva) with **scripting** turned on (Settings › Scripting), and either
  - file system access for scripts, to run the reader from the Script Editor (no MCP needed), or
  - the **MCP server enabled** (it listens on `http://[::1]:6767/sse`), to let the command line
    drive Affinity. For the `pdf` command, also allow the MCP server's scripts **file access**
    (they may only write to the Desktop; the tool moves the file from there).
- Python 3.9 or newer.
- Optional: [PyMuPDF](https://pymupdf.readthedocs.io) for reference PDFs and placed PDF pages,
  [fontTools](https://github.com/fonttools/fonttools) for exact first baselines without a reference PDF.

## Installation

```bash
pip install "affinity-export-idml[all] @ git+https://github.com/aknoerig/affinity-export-idml"
```

or from a clone:

```bash
git clone https://github.com/aknoerig/affinity-export-idml
cd affinity-export-idml
pip install -e ".[all]"
```

## Quick start

### Without MCP: run the reader in Affinity's Script Editor

1. In Affinity, open Window › Scripting, create a new script in the Script Editor and paste the
   contents of [`affinity_export_idml/dump.js`](affinity_export_idml/dump.js). Save it to your
   Scripts Library to reuse it (Window › General › Scripts).
2. With the document in front, run the script. It writes `<document>.affinity.json` next to the
   document (or to the Desktop if it may not write there) and shows the path.
3. Optionally export a PDF from Affinity (File › Export › PDF) as reference, then convert:

```bash
affinity-export-idml idml Brochure.affinity.json Brochure.idml \
    --search ~/Projects/Brochure/Images --reference-pdf Brochure.pdf
```

### With MCP: drive Affinity from the command line

Open the document in Affinity, then:

```bash
# 1. read the document (the front one, or pick one by name)
affinity-export-idml dump brochure.affinity.json --document Brochure

# 2. optional but recommended: a PDF export as reference
affinity-export-idml pdf brochure-affinity.pdf --document Brochure

# 3. build the IDML; images are searched by file name in the given folders
affinity-export-idml idml brochure.affinity.json brochure.idml \
    --search ~/Projects/Brochure/Images --search ~/Projects/Brochure/Plans \
    --reference-pdf brochure-affinity.pdf
```

Open `brochure.idml` in your layout application and save it in its own format.

`affinity-export-idml export brochure.idml [options]` does steps 1 and 3 in one go.
`python -m affinity_export_idml` works as well.

## Options

| Option | |
|---|---|
| `--document NAME` | Pick one of several open documents by part of its file name. Default: the front document. |
| `--search DIR` | Folder searched (recursively, in the given order) for linked images and PDFs by file name. Repeatable. |
| `--images MAP.json` | `{"frame name or embedded file name": "path"}`. Takes precedence over the search: for images that were embedded without a file name, or when the same file name exists in several folders (the tool warns about those). |
| `--colors MAP.json` | `{"#rrggbb": "swatch name"}`. Colours without a name become swatches named by their hex value. |
| `--text-links MAP.json` | `{"text": "url"}` – hyperlinks on every occurrence of the text, e.g. `tel:` and `mailto:` links. |
| `--reference-pdf PDF` | PDF export of the same document, see below. |
| `--title TEXT` | Document title. |

Examples of the mapping files are in [`examples/`](examples).

## What is converted

- pages (size from the document's DPI), layers in their order
- rectangles, lines and Bézier shapes with fill, stroke and opacity
- linear gradients with opacity stops (as gradient feather; see below)
- text frames, including rotated ones, with
  - one IDML paragraph style per Affinity paragraph style (built from its most common formatting)
    and local overrides where text differs
  - font, size, leading, tracking, colour, all caps, underline, super-/subscript, scaling,
    alignment, indents, space before/after
  - vertical justification (inferred from the position of the glyphs)
  - first baseline at the position Affinity uses
- images and placed PDF pages as **links** to the original files, with the same crop and scale
- hyperlinks – from the reference PDF (page targets and URLs, attached to the frame under the link)
  and from `--text-links`

## Limitations

The Affinity scripting interface does not expose everything:

| Missing in the SDK | Workaround |
|---|---|
| paragraph rules (e.g. table rules) | taken from the reference PDF and added as separate lines on the top layer – they do not move with the text |
| hyperlinks | taken from the reference PDF; links on text become links on the whole text frame |
| vertical justification of text frames | inferred from the glyph area |
| text frame insets | assumed 0 |
| effects (shadows, blur, …), adjustments and pixel edits of images | not converted; images are linked to the original files, so edits made inside Affinity are lost – export the edited image as a file and link that instead |

Character styles are not recreated (their formatting is kept as local overrides). Text threaded
across several frames has not been tested.

## Layout-app specifics

Some choices compensate for how layout applications read IDML. They were tuned with DesignCraft:

- **First baseline.** Affinity places the first baseline of a top-aligned frame at the height of the
  capital "H". Applications compute "cap height" differently (DesignCraft uses the font's OS/2 value,
  which for some fonts is several percent lower), so the offset is written as a fixed value: exact
  from the reference PDF, else measured from the installed font with fontTools.
- **Gradient feathers with more than two stops** are split into strips with two stops each, because
  DesignCraft only evaluates the first and last stop.
- **Single-line composer.** Affinity breaks lines one at a time; the paragraph composer of other apps
  breaks differently, so styles use the single-line composer.
- **Numbers like "2021/22"** are marked no-break, because DesignCraft breaks after the slash.
- **Layer order.** Layers are listed bottom to top.
- DesignCraft drops `tel:` links when exporting PDF (they work inside the document).

## Checking the result

Export a PDF from your layout application and compare it with Affinity's PDF:

```bash
python tools/compare_pdfs.py brochure-affinity.pdf brochure-other.pdf diff/   # links, text, pixels per page
python tools/compare_baselines.py brochure-affinity.pdf brochure-other.pdf    # baseline offsets per font and size
```

## Development

```bash
pip install -e ".[dev]"
pytest
```

The tests use a small synthetic document, so they run without Affinity. `affinity_export_idml/dump.js`
is the reader for both routes (it detects whether the MCP client prepended `pickDoc()`) and documents
the JSON format; the MCP client is in `affinity.py`, the IDML writer in `idml.py`. Changes to
`dump.js` can only be checked in Affinity: both routes should give identical JSON for the same document.

## License

[MIT](LICENSE). Not affiliated with Canva, Adobe or DesignCraft. Affinity is a trademark of Canva,
InDesign of Adobe.
