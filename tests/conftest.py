"""A small synthetic Affinity dump (same format as dump.js writes) used by the tests."""
import copy
import zipfile
import xml.etree.ElementTree as ET

import pytest

S = 4 / 3  # 96 dpi: points -> document units


def glyph(size_pt=24, color="#222222", family="TestSans", style="Regular", leading_pt=30, **kw):
    g = {"ps": family + "-" + style, "fam": family, "sty": style, "sz": size_pt * S, "tr": 0,
         "fill": {"k": "solid", "c": color, "a": 1}, "caps": 0, "ul": 0, "bs": 0, "sx": 1, "sy": 1,
         "lo": 1, "al": leading_pt * S, "ss": 0, "cs": ""}
    g.update(kw)
    return g


def para(style="Body", align=0, space_after=0, **kw):
    p = {"al": align, "lt": 2, "abl": 40, "li": 0, "ri": 0, "fi": 0, "sb": 0, "sa": space_after * S,
         "st": style, "kwn": 0, "hy": False}
    p.update(kw)
    return p


def node(t, box, depth=2, layer="", d="", **kw):
    """box in points; bxf = the usual 96-dpi base-to-spread matrix"""
    n = {"t": t, "d": d, "layer": layer, "depth": depth, "box": list(box), "lbox": list(box),
         "bxf": [S, 0, 0, 0, S, 0], "op": 1, "vis": True}
    n.update(kw)
    return n


def rect_curves(b):
    x0, y0, x1, y1 = b
    pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    return [{"closed": True, "bz": [[*pts[i], *pts[i], *pts[(i + 1) % 4], *pts[(i + 1) % 4]] for i in range(4)]}]


def text_frame(box, text, runs, paras, ink, layer="Text", **kw):
    return node("FrameTextNode", box, layer=layer, text=text, runs=runs, paras=paras, ink=ink, bfill=None, **kw)


def build_dump():
    items = []

    def add(n):
        n["id"] = len(items)
        items.append(n)
        return n

    add({"t": "SpreadNode", "d": "", "layer": "", "depth": 0, "box": [0, 0, 1920, 1080]})
    # layers (bottom to top)
    add(node("ContainerNode", [0, 0, 1920, 1080], depth=1, d="Background"))
    add(node("ShapeNode", [0, 0, 1920, 1080], layer="Background", d="Page background", shape="Rectangle",
             fill={"k": "solid", "c": "#F6F4EF", "a": 1}, stroke=None, curves=rect_curves([0, 0, 1920, 1080])))
    # three-stop vertical gradient: 40 % -> 0 % -> 90 % opacity
    add(node("ShapeNode", [0, 0, 1920, 1080], layer="Background", d="Shade", shape="Rectangle", stroke=None,
             curves=rect_curves([0, 0, 1920, 1080]),
             fill={"k": "grad", "type": 0, "xf": {"0": 0, "1": -1080, "2": 960, "3": 1080, "4": 0, "5": 0},
                   "stops": [{"pos": 0, "mid": .5, "c": "#101010", "a": .4}, {"pos": .5, "mid": .5, "c": "#101010", "a": 0},
                             {"pos": 1, "mid": .5, "c": "#101010", "a": .9}]}))
    add(node("ContainerNode", [0, 0, 1920, 1080], depth=1, d="Images"))
    frame = add(node("ShapeNode", [100, 100, 500, 300], layer="Images", d="Picture: photo", shape="Rectangle", pf=True,
                     fill=None, stroke=None, curves=rect_curves([100, 100, 500, 300])))
    add(node("ImageNode", [100, 50, 500, 250], depth=3, layer="Images", path="photo.png", px=[200, 100]))
    add(node("ContainerNode", [0, 0, 1920, 1080], depth=1, d="Lines"))
    add(node("PolyCurveNode", [100, 400, 900, 400], layer="Lines", shape=None, fill=None,
             stroke={"fill": {"k": "solid", "c": "#dcd6cc", "a": 1}, "wpt": 1, "cap": 0, "align": 0},
             curves=[{"closed": False, "bz": [[100, 400, 100, 400, 900, 400, 900, 400]]}]))
    add(node("ContainerNode", [0, 0, 1920, 1080], depth=1, d="Text"))
    # top-aligned frame: two paragraphs, a coloured run, a phone number (text link) and "2021/22"
    t = "Call +1 555 0100 since 2021/22\nSecond paragraph"
    add(text_frame([100, 500, 900, 600], t,
                   runs=[{"i": 0, "g": glyph()}, {"i": 5, "g": glyph(color="#cc0000")}, {"i": 16, "g": glyph()}],
                   paras=[{"i": 0, "p": para()}, {"i": 31, "p": para(space_after=10)}],
                   ink=[100, 500, 600, 560]))
    # rotated tab (reads bottom to top), centred in its frame
    add(text_frame([1868, 0, 1920, 267], "A · Tab", runs=[{"i": 0, "g": glyph(size_pt=15)}],
                   paras=[{"i": 0, "p": para(style="Tab", align=1)}], ink=[1887, 30, 1901, 236],
                   lbox=[0, 0, 267, 52], bxf=[0, S, 1868 * S, -S, 0, 267 * S]))
    # footnote at the bottom of its frame, ending with an empty paragraph
    add(text_frame([100, 780, 500, 1016], "Simplified drawing.\n",
                   runs=[{"i": 0, "g": glyph(size_pt=18)}],
                   paras=[{"i": 0, "p": para(style="Note")}, {"i": 20, "p": para(style="Note")}], ink=[100, 891, 480, 980]))
    # empty frame with a style that has no text
    add(text_frame([1000, 900, 1200, 950], "", runs=[], paras=[{"i": 0, "p": para(style="Unused")}], ink=None))

    page2 = [{"t": "SpreadNode", "d": "", "layer": "", "depth": 0, "box": [0, 0, 1920, 1080], "id": 0}]
    n = node("ContainerNode", [0, 0, 1920, 1080], depth=1, d="Text")
    n["id"] = 1
    page2.append(n)
    n = text_frame([100, 100, 900, 200], "Page two", runs=[{"i": 0, "g": glyph()}], paras=[{"i": 0, "p": para()}], ink=[100, 100, 300, 117])
    n["id"] = 2
    page2.append(n)
    return {"meta": {"w": 2560, "h": 1440, "dpi": 96, "title": "test", "path": "/tmp/test.af", "pages": 2},
            "spreads": {"1": items, "2": page2}}


@pytest.fixture
def dump_data():
    return copy.deepcopy(build_dump())


class Idml:
    """Opened IDML package with parsed XML parts."""
    def __init__(self, path):
        self.zip = zipfile.ZipFile(path)
        self.names = self.zip.namelist()
        self.text = {n: self.zip.read(n).decode("utf-8") for n in self.names if n != "mimetype"}
        self.xml = {n: ET.fromstring(self.zip.read(n)) for n in self.names if n.endswith(".xml")}

    def all(self, tag):
        return [e for root in self.xml.values() for e in root.iter(tag)]

    def stories(self):
        return {n: x for n, x in self.xml.items() if n.startswith("Stories/")}

    def spreads(self):
        return [self.xml[n] for n in self.names if n.startswith("Spreads/")]


@pytest.fixture
def open_idml():
    return Idml
