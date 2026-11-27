"""Builds an IDML package from an Affinity document dump (see dump.js for the format).

The output has been tested with DesignCraft; it follows the IDML structure InDesign writes, but some
choices are tuned to DesignCraft's IDML import (see README, "Layout-app specifics").
"""
import collections
import html
import json
import math
import os
import re
import unicodedata
import zipfile

from . import fonts, reference_pdf

LINE_SEP, PARA_SEP = " ", " "
PARA_BREAKS = "\n\r" + PARA_SEP

JUSTIFICATION = {0: "LeftAlign", 1: "CenterAlign", 2: "RightAlign", 3: "LeftJustified", 4: "FullyJustified"}
CAPITALIZATION = {0: "Normal", 1: "SmallCaps", 2: "AllCaps", 3: "AllCaps", 4: "CapToSmallCap"}
DEFAULT_STYLE = "Default"
NS = 'xmlns:idPkg="http://ns.adobe.com/AdobeInDesign/idml/1.0/packaging" DOMVersion="16.0"'
XML_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'


# ---------------------------------------------------------------- helpers
def esc(s):
    return html.escape(str(s), quote=True)


def num(v):
    s = ("%.4f" % v).rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


class Ids:
    """Sequential, deterministic IDML ids (u201, u202, ...)."""
    def __init__(self):
        self.n = 0x200

    def __call__(self):
        self.n += 1
        return "u%x" % self.n


def find_all(name, dirs):
    """All files called `name` below `dirs` (Unicode-normalised: macOS stores decomposed names)."""
    want = unicodedata.normalize("NFC", name)
    out = []
    for d in dirs:
        for root, _, files in os.walk(d):
            out += [os.path.join(root, f) for f in sorted(files) if unicodedata.normalize("NFC", f) == want]
    return out


def pdf_size(path):
    try:
        import pymupdf as fitz  # PyMuPDF
        r = fitz.open(path)[0].rect
        return r.width, r.height
    except Exception:
        with open(path, "rb") as f:
            data = f.read()
        m = re.search(rb"/MediaBox\s*\[\s*([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)", data)
        x0, y0, x1, y1 = map(float, m.groups())
        return x1 - x0, y1 - y0


def file_uri(p):
    p = unicodedata.normalize("NFC", os.path.abspath(p)).replace(os.sep, "/")
    if not p.startswith("/"):
        p = "/" + p  # Windows drive letters
    return "file:" + p.replace("%", "%25").replace(" ", "%20")


def iou(a, b):
    """Intersection over union of two boxes."""
    ov = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
    un = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - ov
    return ov / un if un > 0 else 0


# ---------------------------------------------------------------- colours
class Colors:
    """Collects the colours used; named swatches via an optional {"#rrggbb": "name"} map."""
    def __init__(self, names=None):
        self.names = {k.lower(): v for k, v in (names or {}).items()}
        self.used = collections.OrderedDict()

    def ref(self, hexc):
        hexc = hexc.lower()
        if hexc not in self.used:
            self.used[hexc] = self.names.get(hexc, hexc)
        return "Color/" + self.used[hexc]

    def xml(self):
        out = []
        for h, n in self.used.items():
            r, g, b = (int(h[i:i + 2], 16) for i in (1, 3, 5))
            out.append('\t<Color Self="Color/%s" Model="Process" Space="RGB" ColorValue="%d %d %d" ColorOverride="Normal" '
                       'AlternateSpace="NoAlternateColor" AlternateColorValue="" Name="%s" ColorEditable="true" ColorRemovable="true" '
                       'Visible="true" SwatchCreatorID="7937"/>' % (esc(n), r, g, b, esc(n)))
        return "\n".join(out)


# ---------------------------------------------------------------- text attributes
def char_attrs(g, colors, k):
    """IDML character attributes from a dumped glyph run; k = document units -> points."""
    a = {"font": g["fam"], "FontStyle": g["sty"], "PointSize": round(g["sz"] * k, 3),
         "Tracking": round(g["tr"] * 1000, 2), "Capitalization": CAPITALIZATION.get(g["caps"], "Normal"),
         "Underline": "true" if g["ul"] else "false",
         "BaselineShift": round(g["bs"] * k, 3), "HorizontalScale": round(g["sx"] * 100, 2), "VerticalScale": round(g["sy"] * 100, 2)}
    a["leading"] = round(g["al"] * k, 3) if g["lo"] == 1 else "Auto"
    f = g.get("fill")
    a["FillColor"] = colors.ref(f["c"]) if f and f.get("k") == "solid" else "Swatch/None"
    if g.get("ss") == 1:
        a["Position"] = "Superscript"
    elif g.get("ss") == 2:
        a["Position"] = "Subscript"
    return a


def para_attrs(p, k):
    return {"Justification": JUSTIFICATION.get(p["al"], "LeftAlign"), "LeftIndent": round(p["li"] * k, 3), "RightIndent": round(p["ri"] * k, 3),
            "FirstLineIndent": round(p["fi"] * k, 3), "SpaceBefore": round(p["sb"] * k, 3), "SpaceAfter": round(p["sa"] * k, 3),
            "Hyphenation": "true" if p["hy"] else "false", "KeepWithNext": int(p["kwn"] or 0),
            "Composer": "HL Single"}  # Affinity breaks line by line, not with a paragraph composer


def attr_xml(a):
    """Split attributes into XML attributes and <Properties> children."""
    attrs = " ".join('%s="%s"' % (key, esc(num(v) if isinstance(v, float) else v)) for key, v in a.items() if key not in ("font", "leading"))
    props = []
    if "font" in a:
        props.append('<AppliedFont type="string">%s</AppliedFont>' % esc(a["font"]))
    if "leading" in a:
        props.append('<Leading type="enumeration">Auto</Leading>' if a["leading"] == "Auto" else '<Leading type="unit">%s</Leading>' % num(a["leading"]))
    return attrs, props


def style_self(name):
    return "ParagraphStyle/" + name.replace(":", "%3a")


def vertical_justification(it, local_box, m):
    """Infer the frame's vertical justification (the SDK does not expose it) from the glyph area.

    Affinity puts the first baseline of a top-aligned frame at cap height, so top-aligned text
    starts right at the top edge. A clear gap above means centred (gaps equal) or bottom-aligned
    (gap below smaller – possibly an empty last paragraph).
    """
    ink = it.get("ink")
    if not ink or not it["text"].strip():
        return "TopAlign"
    a, b, c, d, e, f = m
    det = a * d - b * c
    if abs(det) < 1e-9:
        return "TopAlign"
    ys = []
    for x, y in ((ink[0], ink[1]), (ink[2], ink[1]), (ink[0], ink[3]), (ink[2], ink[3])):
        x, y = x - e, y - f
        ys.append((-b * x + a * y) / det)
    top_gap = min(ys) - local_box[1]
    bottom_gap = local_box[3] - max(ys)
    if top_gap > 4 and abs(top_gap - bottom_gap) <= max(4, 0.2 * (top_gap + bottom_gap)):
        return "CenterAlign"
    if top_gap > 4 and bottom_gap < top_gap:
        return "BottomAlign"
    return "TopAlign"


# ---------------------------------------------------------------- geometry
def rect_paths(b):
    x0, y0, x1, y1 = b
    return [{"closed": True, "pts": [(x, y, x, y, x, y) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]}]


def curve_paths(curves):
    """Bezier segments [x0,y0,c1x,c1y,c2x,c2y,x1,y1] -> IDML path points (anchor, left, right)."""
    out = []
    for c in curves:
        bz = c["bz"]
        if not bz:
            continue
        pts = []
        for i, b in enumerate(bz):
            prev = bz[i - 1] if i > 0 else (bz[-1] if c["closed"] else None)
            left = (prev[4], prev[5]) if prev else (b[0], b[1])
            pts.append((b[0], b[1], left[0], left[1], b[2], b[3]))
        if not c["closed"]:
            last = bz[-1]
            pts.append((last[6], last[7], last[4], last[5], last[6], last[7]))
        out.append({"closed": c["closed"], "pts": pts})
    return out


def axis_rect(curves):
    """[x0, y0, x1, y1] if the curves form one axis-aligned rectangle, else None."""
    if len(curves) != 1 or not curves[0]["closed"] or len(curves[0]["bz"]) != 4:
        return None
    pts = [(b[0], b[1]) for b in curves[0]["bz"]]
    for b in curves[0]["bz"]:
        if (abs(b[2] - b[0]) > .01 or abs(b[3] - b[1]) > .01) and (abs(b[2] - b[6]) > .01 or abs(b[3] - b[7]) > .01):
            return None
    xs = sorted(set(round(p[0], 3) for p in pts))
    ys = sorted(set(round(p[1], 3) for p in pts))
    if len(xs) <= 2 and len(ys) <= 2:
        return [xs[0], ys[0], xs[-1], ys[-1]]
    return None


def path_xml(subpaths):
    out = []
    for sp in subpaths:
        out.append('<GeometryPathType PathOpen="%s"><PathPointArray>%s</PathPointArray></GeometryPathType>' % (
            "false" if sp["closed"] else "true",
            "".join('<PathPointType Anchor="%s %s" LeftDirection="%s %s" RightDirection="%s %s"/>' % tuple(num(v) for v in p[:6]) for p in sp["pts"])))
    return "<Properties><PathGeometry>%s</PathGeometry></Properties>" % "".join(out)


# ---------------------------------------------------------------- writer
class Writer:
    """
    data       dump as written by affinity.dump(): {"meta": {...}, "spreads": {"1": [...], ...}}
    search     folders searched (in order) for linked images/PDFs by file name
    images     {"frame name" or "embedded file name": "path"} – takes precedence over the search
    colors     {"#rrggbb": "swatch name"}
    title      document title
    reference_pdf   PDF export of the same document: adds paragraph rules and hyperlinks and
                    the exact first baselines (all of which the SDK does not expose)
    text_links {"text": "url"} – hyperlinks on every occurrence of the text (e.g. phone, e-mail)
    """

    def __init__(self, data, search=(), images=None, colors=None, title=None, reference_pdf=None, text_links=None):
        self.meta = data.get("meta", {})
        self.spreads = data["spreads"] if "spreads" in data else data
        self.search = list(search)
        self.images = images or {}
        self.title = title
        self.pdf = reference_pdf
        self.text_links = text_links or {}
        self.colors = Colors(colors)
        self.id = Ids()
        self.k = 72.0 / self.meta["dpi"] if self.meta.get("dpi") else 0.75  # document units -> points
        self.W = self.meta["w"] * self.k if self.meta.get("w") else 1920.0
        self.H = self.meta["h"] * self.k if self.meta.get("h") else 1080.0
        self.stories, self.layers, self.links = [], [], []
        self.styles, self.page_ids = {}, {}
        self.extra, self.lines = {}, {}
        self.missing, self.warnings = [], []

    # ---- paragraph styles: per name, the most frequent formatting
    def collect_styles(self):
        votes = collections.defaultdict(collections.Counter)
        pvotes = collections.defaultdict(collections.Counter)
        families = collections.Counter()
        for items in self.spreads.values():
            for it in items:
                if it["t"] != "FrameTextNode":
                    continue
                for r in it["runs"]:
                    families[r["g"]["fam"]] += 1
                for p in it["paras"]:
                    name = p["p"]["st"] or DEFAULT_STYLE
                    rs = [r for r in it["runs"] if r["i"] <= p["i"]]
                    if not rs:
                        continue
                    votes[name][json.dumps(char_attrs(rs[-1]["g"], self.colors, self.k), sort_keys=True)] += 1
                    pvotes[name][json.dumps(para_attrs(p["p"], self.k), sort_keys=True)] += 1
        self.default_font = families.most_common(1)[0][0] if families else "Arial"
        for items in self.spreads.values():  # styles used only by empty frames
            for it in items:
                for p in it.get("paras", []):
                    name = p["p"]["st"] or DEFAULT_STYLE
                    if name not in votes:
                        votes[name][json.dumps({"font": self.default_font, "FontStyle": "Regular", "PointSize": 12.0}, sort_keys=True)] += 1
                        pvotes[name][json.dumps(para_attrs(p["p"], self.k), sort_keys=True)] += 1
        for name in votes:
            self.styles[name] = (json.loads(votes[name].most_common(1)[0][0]), json.loads(pvotes[name].most_common(1)[0][0]))

    def styles_xml(self):
        out = []
        for name, (ca, pa) in sorted(self.styles.items()):
            a = dict(pa)
            a.update(ca)
            attrs, props = attr_xml(a)
            out.append('\t\t<ParagraphStyle Self="%s" Name="%s" Imported="false" NextStyle="%s" %s>\n\t\t\t<Properties>\n'
                       '\t\t\t\t<BasedOn type="string">$ID/[No paragraph style]</BasedOn>\n\t\t\t\t%s\n\t\t\t</Properties>\n\t\t</ParagraphStyle>'
                       % (esc(style_self(name)), esc(name), esc(style_self(name)), attrs, "\n\t\t\t\t".join(props)))
        return "\n".join(out)

    # ---- stories
    def story(self, it):
        sid = self.id()
        t = it["text"]
        runs = it["runs"]
        link_ranges = []
        for txt, url in self.text_links.items():
            i = t.find(txt)
            while i >= 0:
                link_ranges.append((i, i + len(txt), url))
                i = t.find(txt, i + len(txt))
        # keep "2021/22" together: some apps (DesignCraft) break after the slash, Affinity does not
        nobreak = [(m.start(), m.end()) for m in re.finditer(r"\d+/\d+", t)]
        bounds = sorted(set([r["i"] for r in runs] + [0] + [x for a, b, _ in link_ranges for x in (a, b)] + [x for r in nobreak for x in r]))
        parts = []
        paras = it["paras"]
        for pi, p in enumerate(paras):
            ps = p["i"]
            pe = paras[pi + 1]["i"] if pi + 1 < len(paras) else len(t) + 1
            name = p["p"]["st"] or DEFAULT_STYLE
            sca, spa = self.styles[name]
            pattrs, pprops = attr_xml({key: v for key, v in para_attrs(p["p"], self.k).items() if spa.get(key) != v})
            body = []
            cuts = [ps] + [b for b in bounds if ps < b < pe] + [pe]
            for a, b in zip(cuts, cuts[1:]):
                seg = t[a:min(b, len(t))]
                brk = False
                if seg and seg[-1] in PARA_BREAKS:
                    seg, brk = seg[:-1], True
                rs = [r for r in runs if r["i"] <= a]
                ca = {key: v for key, v in char_attrs(rs[-1]["g"], self.colors, self.k).items() if sca.get(key) != v} if rs else {}
                if any(x <= a and b <= y for x, y in nobreak):
                    ca["NoBreak"] = "true"
                cattrs, cprops = attr_xml(ca)
                content = ""
                for chunk in re.split("(%s)" % LINE_SEP, seg):
                    if chunk == LINE_SEP:
                        content += "<Content>%s</Content>" % LINE_SEP  # forced line break
                    elif chunk:
                        content += "<Content>%s</Content>" % esc(chunk)
                if not content and not brk and a < len(t):
                    continue
                lk = next((i for i, (x, y, _) in enumerate(link_ranges) if x <= a and b <= y), None)
                body.append((lk, '\t\t\t<CharacterStyleRange AppliedCharacterStyle="CharacterStyle/$ID/[No character style]" %s>%s%s%s</CharacterStyleRange>'
                             % (cattrs, ("<Properties>%s</Properties>" % "".join(cprops)) if cprops else "", content, "<Br/>" if brk else "")))
            merged = []
            for lk, x in body:
                if lk is not None and merged and merged[-1][0] == lk:
                    merged[-1][1].append(x)
                else:
                    merged.append((lk, [x]))
            body = []
            for lk, xs in merged:
                if lk is None:
                    body.extend(xs)
                    continue
                src = self.id()
                lname = "Link %d" % (len(self.links) + 1)
                body.append('\t\t\t<HyperlinkTextSource Self="%s" Name="%s" Hidden="false">\n%s\n\t\t\t</HyperlinkTextSource>' % (src, lname, "\n".join(xs)))
                self.links.append(("", src, "url", link_ranges[lk][2], lname))
            parts.append('\t\t<ParagraphStyleRange AppliedParagraphStyle="%s" %s>%s\n%s\n\t\t</ParagraphStyleRange>'
                         % (esc(style_self(name)), pattrs, ("<Properties>%s</Properties>" % "".join(pprops)) if pprops else "", "\n".join(body)))
        xml = (XML_HEAD + '<idPkg:Story %s>\n\t<Story Self="%s" AppliedTOCStyle="n" TrackChanges="false" StoryTitle="$ID/">\n'
               '\t\t<StoryPreference OpticalMarginAlignment="false" OpticalMarginSize="12" FrameType="TextFrameType" StoryOrientation="Horizontal" StoryDirection="LeftToRightDirection"/>\n'
               '%s\n\t</Story>\n</idPkg:Story>\n') % (NS, sid, "\n".join(parts))
        self.stories.append((sid, xml))
        return sid

    # ---- page items
    def common_attrs(self, it, layer):
        return 'Name="%s" ItemLayer="%s" Visible="%s" Locked="false"' % (esc(it.get("d") or "$ID/"), self.layer_id(layer), "true" if it.get("vis", True) else "false")

    def fill_attr(self, f):
        if f and f.get("k") == "solid":
            return 'FillColor="%s" FillTint="100"' % self.colors.ref(f["c"])
        if f and f.get("k") == "grad":  # colour of the last stop; opacity goes into a gradient feather
            return 'FillColor="%s" FillTint="100"' % self.colors.ref(f["stops"][-1]["c"])
        return 'FillColor="Swatch/None"'

    def stroke_attr(self, s):
        if not s or not s.get("fill") or s["fill"].get("k") != "solid" or not s.get("wpt"):
            return 'StrokeColor="Swatch/None" StrokeWeight="0"'
        cap = {0: "ButtEndCap", 1: "RoundEndCap", 2: "ProjectingEndCap"}.get(s.get("cap"), "ButtEndCap")
        align = {0: "CenterAlignment", 1: "InsideAlignment", 2: "OutsideAlignment"}.get(s.get("align"), "CenterAlignment")
        return 'StrokeColor="%s" StrokeWeight="%s" StrokeTint="100" StrokeType="StrokeStyle/$ID/Solid" EndCap="%s" StrokeAlignment="%s"' % (
            self.colors.ref(s["fill"]["c"]), num(s["wpt"]), cap, align)

    def transparency(self, it, fill=None):
        parts = []
        op = it.get("op", 1)
        if op is not None and op < 0.999:
            parts.append('<BlendingSetting BlendMode="Normal" Opacity="%s"/>' % num(op * 100))
        if fill and fill.get("k") == "grad":
            xf = fill.get("xf") or {}
            dx, dy = float(xf.get("0", 1)), float(xf.get("3", 0))
            stops = "".join('<OpacityGradientStop Self="%s" Opacity="%s" Location="%s" Midpoint="%s"/>' % (
                self.id(), num(s["a"] * 100), num(s["pos"] * 100), num(s.get("mid", .5) * 100)) for s in fill["stops"])
            kind = "Radial" if fill.get("type") == 1 else "Linear"
            parts.append('<GradientFeatherSetting Applied="true" Type="%s" Angle="%s">%s</GradientFeatherSetting>' % (kind, num(math.degrees(math.atan2(-dy, dx))), stops))
        return "<TransparencySetting>%s</TransparencySetting>" % "".join(parts) if parts else ""

    def layer_id(self, name):
        name = name or "Layer 1"
        for n, i in self.layers:
            if n == name:
                return i
        i = self.id()
        self.layers.append((name, i))
        return i

    def first_baseline(self, it, first_len):
        """Distance of the first baseline from the frame top according to the reference PDF."""
        lines = self.lines.get(it["_page"])
        if not lines:
            return None
        key = "".join(it["text"][:first_len].split()).lower()[:12]
        if not key:
            return None
        x0, y0, x1, y1 = it["box"]
        sz = max(r["g"]["sz"] for r in it["runs"]) * self.k if it["runs"] else 12

        def same(t):
            n = min(len(key), len(t), 12)
            return n >= min(len(key), 3) and t[:n] == key[:n]
        cands = [(t, x, y) for t, x, y, s in lines if x0 - 3 <= x <= x1 + 3 and y0 - sz * 0.5 <= y <= y1 + sz and same(t)]
        if not cands:
            return None
        guess = y0 + 0.7 * sz  # expected near cap height
        _, _, y = min(cands, key=lambda c: abs(c[2] - guess))
        if not (-0.2 * sz <= y - y0 <= 1.5 * sz):
            return None
        return y - y0

    def text_frame(self, it, layer):
        bx = it["bxf"]
        rotated = abs(bx[0]) < 1e-6 or abs(bx[1]) > 1e-6
        if rotated:  # keep the frame's own rotation; text frames are never scaled
            m = [bx[0] * self.k, bx[3] * self.k, bx[1] * self.k, bx[4] * self.k, bx[2] * self.k, bx[5] * self.k]
            box = it["lbox"]
        else:
            m = [1, 0, 0, 1, 0, 0]
            box = it["box"]
        vj = vertical_justification(it, box, m)
        # first baseline: exact from the reference PDF, else H height of the first-line font
        first_len = len(re.split("[\n\r%s%s]" % (LINE_SEP, PARA_SEP), it["text"])[0])
        fr = [r for r in it["runs"] if r["i"] <= max(first_len - 1, 0)]
        ratio = fonts.cap_ratio(fr[0]["g"]["ps"]) if fr else None
        exact = None if rotated or vj != "TopAlign" else self.first_baseline(it, first_len)
        if exact is not None:
            fb = 'FirstBaselineOffset="FixedHeight" MinimumFirstBaselineOffset="%s"' % num(exact)
        elif ratio:
            fb = 'FirstBaselineOffset="FixedHeight" MinimumFirstBaselineOffset="%s"' % num(ratio * max(r["g"]["sz"] for r in fr) * self.k)
        else:
            fb = 'FirstBaselineOffset="CapHeight" MinimumFirstBaselineOffset="0"'
        sid = self.story(it)
        fid = self.id()
        it["_self"] = fid
        xf = " ".join(num(v) for v in (m[0], m[1], m[2], m[3], m[4], m[5] - self.H / 2))
        return ('\t\t<TextFrame Self="%s" ParentStory="%s" PreviousTextFrame="n" NextTextFrame="n" ContentType="TextType" %s '
                'AppliedObjectStyle="ObjectStyle/$ID/[Normal Text Frame]" ItemTransform="%s" %s StrokeColor="Swatch/None" StrokeWeight="0">'
                '%s%s<TextFramePreference TextColumnCount="1" %s VerticalJustification="%s" AutoSizingType="Off"><Properties><InsetSpacing type="list">'
                '<ListItem type="unit">0</ListItem><ListItem type="unit">0</ListItem><ListItem type="unit">0</ListItem><ListItem type="unit">0</ListItem>'
                '</InsetSpacing></Properties></TextFramePreference></TextFrame>') % (
            fid, sid, self.common_attrs(it, layer), xf, self.fill_attr(it.get("bfill")),
            path_xml(rect_paths(box)), self.transparency(it), fb, vj)

    def resolve_image(self, img):
        path = img.get("path") or ""
        name = os.path.basename(path)
        for key in (img.get("_frame") or "", name):  # 1. explicit mapping
            if key and key in self.images:
                return self.images[key]
        if path and os.path.isabs(path) and os.path.exists(path):  # 2. absolute path still valid
            return path
        if name:  # 3. first match in the search folders
            hits = find_all(name, self.search)
            if len(hits) > 1:
                self.warnings.append("%r found %d times, using %s (pin it with --images)" % (name, len(hits), hits[0]))
            if hits:
                return hits[0]
        return None

    def graphic(self, img):
        """Linked image or PDF page inside a frame; coordinates are page coordinates."""
        found = self.resolve_image(img)
        if not found:
            self.missing.append((img.get("_page"), img.get("_frame"), img.get("path")))
            return ""
        x0, y0, x1, y1 = img["box"]
        ext = os.path.splitext(found)[1].lower()
        gid, lid = self.id(), self.id()
        if ext == ".pdf":
            w, h = pdf_size(found)
            return ('<PDF Self="%s" ItemTransform="%s 0 0 %s %s %s"><Properties><GraphicBounds Left="0" Top="0" Right="%s" Bottom="%s"/></Properties>'
                    '<PDFAttribute PageNumber="1" PDFCrop="CropMedia" TransparentBackground="true"/>'
                    '<Link Self="%s" LinkResourceURI="%s" LinkResourceFormat="$ID/Adobe Portable Document Format (PDF)" StoredState="Normal"/></PDF>') % (
                gid, num((x1 - x0) / w), num((y1 - y0) / h), num(x0), num(y0), num(w), num(h), lid, esc(file_uri(found)))
        px = img.get("px") or [1, 1]
        fmt = {".jpg": "$ID/JPEG", ".jpeg": "$ID/JPEG", ".png": "$ID/Portable Network Graphics (PNG)", ".tif": "$ID/TIFF", ".tiff": "$ID/TIFF"}.get(ext, "$ID/")
        return ('<Image Self="%s" ActualPpi="72 72" ItemTransform="%s 0 0 %s %s %s"><Properties><GraphicBounds Left="0" Top="0" Right="%s" Bottom="%s"/></Properties>'
                '<Link Self="%s" LinkResourceURI="%s" LinkResourceFormat="%s" StoredState="Normal"/></Image>') % (
            gid, num((x1 - x0) / px[0]), num((y1 - y0) / px[1]), num(x0), num(y0), num(px[0]), num(px[1]), lid, esc(file_uri(found)), fmt)

    def gradient_strips(self, it, rect, f, layer, ixf):
        """Linear gradients with more than two opacity stops as strips of two-stop gradient feathers.
        (DesignCraft evaluates only the first and last stop of a gradient feather.)"""
        xf = f.get("xf") or {}
        sx, sy = float(xf.get("2", 0)), float(xf.get("5", 0))
        dx, dy = float(xf.get("0", 1)), float(xf.get("3", 0))
        lb, bx = it["lbox"], it["box"]  # gradient coordinates are local to the shape
        kx = (bx[2] - bx[0]) / ((lb[2] - lb[0]) or 1)
        ky = (bx[3] - bx[1]) / ((lb[3] - lb[1]) or 1)
        p0 = (bx[0] + (sx - lb[0]) * kx, bx[1] + (sy - lb[1]) * ky)
        v = (dx * kx, dy * ky)
        st = f["stops"]
        out = []
        for i in range(len(st) - 1):
            a, b = st[i], st[i + 1]
            q0 = (p0[0] + v[0] * a["pos"], p0[1] + v[1] * a["pos"])
            q1 = (p0[0] + v[0] * b["pos"], p0[1] + v[1] * b["pos"])
            if abs(v[0]) < 1e-6:  # vertical
                seg = [rect[0], max(rect[1], min(q0[1], q1[1])), rect[2], min(rect[3], max(q0[1], q1[1]))]
            elif abs(v[1]) < 1e-6:  # horizontal
                seg = [max(rect[0], min(q0[0], q1[0])), rect[1], min(rect[2], max(q0[0], q1[0])), rect[3]]
            else:
                return None  # diagonal: keep the gradient as it is
            if seg[3] - seg[1] <= 0 or seg[2] - seg[0] <= 0:
                continue
            sub = {"k": "grad", "type": 0, "xf": xf, "stops": [dict(a, pos=0.0), dict(b, pos=1.0)]}
            out.append('\t\t<Rectangle Self="%s" ContentType="Unassigned" %s ItemTransform="%s" FillColor="%s" FillTint="100" StrokeColor="Swatch/None" StrokeWeight="0">%s%s</Rectangle>' % (
                self.id(), self.common_attrs(dict(it, d=(it.get("d") or "Gradient") + " %d/%d" % (i + 1, len(st) - 1)), layer), ixf,
                self.colors.ref(a["c"]), path_xml(rect_paths(seg)), self.transparency(it, sub)))
        return out

    def spread(self, n, items):
        out = []
        pid = self.id()
        self.page_ids[n] = pid
        ixf = "1 0 0 1 0 %s" % num(-self.H / 2)
        children = collections.defaultdict(list)  # images belong to their frame
        for i, it in enumerate(items):
            if it["t"] in ("ImageNode", "EmbeddedDocumentNode"):
                par = [p for p in items[:i] if p["depth"] == it["depth"] - 1][-1]
                it["_page"], it["_frame"] = n, par.get("d", "")
                if par["t"] in ("ShapeNode", "PolyCurveNode"):
                    children[par["id"]].append(it)
                else:
                    it["_own"] = True
        for it in items:
            it["_page"] = n
            t, layer = it["t"], it.get("layer") or ""
            if t == "FrameTextNode":
                out.append(self.text_frame(it, layer))
            elif t in ("ShapeNode", "PolyCurveNode"):
                kids = children.get(it["id"], [])
                # rectangles: the spread box is reliable even when the shape itself is scaled
                if it.get("shape") == "Rectangle":
                    rect = [round(v, 3) for v in it["box"]]
                else:
                    rect = axis_rect(it["curves"]) if isinstance(it.get("curves"), list) else None
                paths = rect_paths(rect) if rect else curve_paths(it["curves"] if isinstance(it.get("curves"), list) else [])
                if not paths:
                    continue
                open_line = len(paths) == 1 and not paths[0]["closed"] and len(paths[0]["pts"]) == 2
                tag = "GraphicLine" if open_line else ("Rectangle" if rect else "Polygon")
                f = it.get("fill")
                if rect and not kids and f and f.get("k") == "grad" and f.get("type") != 1 and len(f["stops"]) > 2:
                    strips = self.gradient_strips(it, rect, f, layer, ixf)
                    if strips is not None:
                        out += strips
                        continue
                g = "".join(self.graphic(k) for k in kids)
                it["_self"] = self.id()
                out.append('\t\t<%s Self="%s" ContentType="%s" %s ItemTransform="%s" %s %s>%s%s%s</%s>' % (
                    tag, it["_self"], "GraphicType" if g else "Unassigned", self.common_attrs(it, layer), ixf,
                    self.fill_attr(f), self.stroke_attr(it.get("stroke")), path_xml(paths), self.transparency(it, f), g, tag))
            elif t in ("ImageNode", "EmbeddedDocumentNode") and it.get("_own"):  # image without a frame
                g = self.graphic(it)
                if g:
                    out.append('\t\t<Rectangle Self="%s" ContentType="GraphicType" %s ItemTransform="%s" FillColor="Swatch/None" StrokeColor="Swatch/None" StrokeWeight="0">%s%s</Rectangle>' % (
                        self.id(), self.common_attrs(it, layer), ixf, path_xml(rect_paths(it["box"])), g))
        for bx, color, w in self.extra.get(n, []):
            layer = self.layers[-1][0] if self.layers else ""  # top layer, so that areas above do not hide them
            pts = [{"closed": False, "pts": [(bx[0], bx[1]) * 3, (bx[2], bx[3]) * 3]}]
            out.append('\t\t<GraphicLine Self="%s" ContentType="Unassigned" Name="Paragraph rule (from PDF)" ItemLayer="%s" Visible="true" Locked="false" ItemTransform="%s" FillColor="Swatch/None" '
                       'StrokeColor="%s" StrokeWeight="%s" StrokeTint="100" StrokeType="StrokeStyle/$ID/Solid" EndCap="ButtEndCap">%s</GraphicLine>' % (
                           self.id(), self.layer_id(layer), ixf, self.colors.ref(color), num(w), path_xml(pts)))
        sid = self.id()
        xml = (XML_HEAD + '<idPkg:Spread %s>\n\t<Spread Self="%s" ShowMasterItems="true" PageCount="1" BindingLocation="0" AllowPageShuffle="true" ItemTransform="1 0 0 1 0 0">\n'
               '\t\t<Page Self="%s" Name="%s" AppliedMaster="%s" GeometricBounds="0 0 %s %s" ItemTransform="1 0 0 1 0 %s">'
               '<MarginPreference ColumnCount="1" ColumnGutter="12" Top="0" Bottom="0" Left="0" Right="0"/></Page>\n%s\n\t</Spread>\n</idPkg:Spread>\n') % (
            NS, sid, pid, n, self.master, num(self.H), num(self.W), num(-self.H / 2), "\n".join(out))
        return sid, pid, xml

    def collect_pdf_links(self):
        """Attach the reference PDF's hyperlinks to page items: the text frame whose glyphs lie inside
        the link area, else the object that best matches the area (e.g. a picture tile)."""
        for n, lst in reference_pdf.links(self.pdf, self.W).items():
            items = self.spreads.get(n) or []
            for rect, kind, target in lst:
                x0, y0, x1, y1 = rect[0] - 4, rect[1] - 4, rect[2] + 4, rect[3] + 4
                hits = [it for it in items if it["t"] == "FrameTextNode" and it.get("ink") and it.get("_self")
                        and x0 <= (it["ink"][0] + it["ink"][2]) / 2 <= x1 and y0 <= (it["ink"][1] + it["ink"][3]) / 2 <= y1]
                if not hits:
                    cands = [it for it in items if it.get("_self") and iou(it["box"], rect) > 0.5]
                    hits = sorted(cands, key=lambda it: -iou(it["box"], rect))[:1]
                if not hits:
                    self.warnings.append("link on page %s to %s: no matching object" % (n, target))
                    continue
                for it in hits:
                    if any(link[0] == it["_self"] for link in self.links):
                        continue
                    self.links.append((it["_self"], "HyperlinkPageItemSource/" + self.id(), kind, target, "Link %d" % (len(self.links) + 1)))

    def links_xml(self):
        out = []
        for k, (item, src, kind, target, name) in enumerate(self.links, 1):
            if item:
                out.append('\t<HyperlinkPageItemSource Self="%s" Name="%s" SourcePageItem="%s" Hidden="false"/>' % (src, name, item))
            if kind == "page":
                if str(target) not in self.page_ids:
                    continue
                dest = "HyperlinkPageDestination/" + self.id()
                out.append('\t<HyperlinkPageDestination Self="%s" Name="%s" DestinationPage="%s" ViewSetting="FitPage" Hidden="false"/>' % (dest, name, self.page_ids[str(target)]))
            else:
                dest = "HyperlinkURLDestination/" + self.id()
                out.append('\t<HyperlinkURLDestination Self="%s" Name="%s" DestinationURL="%s" Hidden="false"/>' % (dest, name, esc(target)))
            out.append('\t<Hyperlink Self="%s" Name="%s" Source="%s" Visible="false" Highlight="None" Width="Thin" BorderStyle="Solid" Hidden="false" DestinationUniqueKey="%d">'
                       '<Properties><Destination type="object">%s</Destination></Properties></Hyperlink>' % (self.id(), name, src, k, dest))
        return out

    def build(self, out_path):
        """Write the IDML package; returns a small report."""
        for n in sorted(self.spreads, key=int):  # layers in Affinity order (bottom to top)
            for it in self.spreads[n]:
                if it["t"] == "ContainerNode" and it["depth"] == 1:
                    self.layer_id(it["d"])
        if self.pdf:
            self.extra = reference_pdf.extra_lines(self.pdf, self.spreads, self.W)
            self.lines = reference_pdf.text_lines(self.pdf, self.W)
        self.collect_styles()
        self.master = self.id()
        spreads = [self.spread(n, self.spreads[n]) for n in sorted(self.spreads, key=int)]
        if self.pdf:
            self.collect_pdf_links()
        link_xml = self.links_xml()
        files = self.resources(len(spreads))
        for sid, _, xml in spreads:
            files["Spreads/Spread_%s.xml" % sid] = xml
        for sid, xml in self.stories:
            files["Stories/Story_%s.xml" % sid] = xml
        files["designmap.xml"] = self.designmap(out_path, spreads, link_xml)
        with zipfile.ZipFile(out_path, "w") as z:
            z.writestr(zipfile.ZipInfo("mimetype"), "application/vnd.adobe.indesign-idml-package", compress_type=zipfile.ZIP_STORED)
            for name, data in files.items():
                z.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED)
        return {"pages": len(spreads), "stories": len(self.stories), "styles": len(self.styles), "colors": len(self.colors.used),
                "links": len(self.links), "missing": self.missing, "warnings": self.warnings}

    def resources(self, page_count):
        files = {"META-INF/container.xml": XML_HEAD + '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                 '<rootfiles><rootfile full-path="designmap.xml" media-type="text/xml"/></rootfiles></container>\n'}
        files["Resources/Graphic.xml"] = (XML_HEAD + '<idPkg:Graphic %s>\n'
            '\t<Color Self="Color/Black" Model="Process" Space="CMYK" ColorValue="0 0 0 100" ColorOverride="Specialblack" Name="Black" ColorEditable="false" ColorRemovable="false" Visible="true"/>\n'
            '\t<Color Self="Color/Paper" Model="Process" Space="CMYK" ColorValue="0 0 0 0" ColorOverride="Specialpaper" Name="Paper" ColorEditable="true" ColorRemovable="false" Visible="true"/>\n'
            '\t<Color Self="Color/Registration" Model="Registration" Space="CMYK" ColorValue="100 100 100 100" ColorOverride="Specialregistration" Name="Registration" ColorEditable="false" ColorRemovable="false" Visible="true"/>\n'
            '%s\n\t<Swatch Self="Swatch/None" Name="None" ColorEditable="false" ColorRemovable="false" Visible="true"/>\n'
            '\t<StrokeStyle Self="StrokeStyle/$ID/Solid" Name="$ID/Solid"/>\n</idPkg:Graphic>\n') % (NS, self.colors.xml())
        families = collections.defaultdict(set)
        for ca, _ in self.styles.values():
            families[ca["font"]].add(ca["FontStyle"])
        for items in self.spreads.values():
            for it in items:
                for r in it.get("runs", []):
                    families[r["g"]["fam"]].add(r["g"]["sty"])
        font_xml = []
        for fam, styles in families.items():
            fid = self.id()
            font_xml.append('\t<FontFamily Self="%s" Name="%s">%s</FontFamily>' % (fid, esc(fam), "".join(
                '<Font Self="%sFont%s" FontFamily="%s" Name="%s %s" FontStyleName="%s" Status="Installed"/>' % (fid, esc(s), esc(fam), esc(fam), esc(s), esc(s)) for s in sorted(styles))))
        files["Resources/Fonts.xml"] = XML_HEAD + '<idPkg:Fonts %s>\n%s\n</idPkg:Fonts>\n' % (NS, "\n".join(font_xml))
        files["Resources/Styles.xml"] = (XML_HEAD + '<idPkg:Styles %s>\n'
            '\t<RootCharacterStyleGroup Self="%s"><CharacterStyle Self="CharacterStyle/$ID/[No character style]" Imported="false" Name="$ID/[No character style]"/></RootCharacterStyleGroup>\n'
            '\t<RootParagraphStyleGroup Self="%s">\n'
            '\t\t<ParagraphStyle Self="ParagraphStyle/$ID/[No paragraph style]" Name="$ID/[No paragraph style]" Imported="false" Justification="LeftAlign" PointSize="12" FillColor="Color/Black" Hyphenation="false">'
            '<Properties><AppliedFont type="string">%s</AppliedFont><Leading type="enumeration">Auto</Leading></Properties></ParagraphStyle>\n'
            '%s\n\t</RootParagraphStyleGroup>\n'
            '\t<RootObjectStyleGroup Self="%s">\n'
            '\t\t<ObjectStyle Self="ObjectStyle/$ID/[None]" Name="$ID/[None]"/>\n'
            '\t\t<ObjectStyle Self="ObjectStyle/$ID/[Normal Graphics Frame]" Name="$ID/[Normal Graphics Frame]"><Properties><BasedOn type="string">$ID/[None]</BasedOn></Properties></ObjectStyle>\n'
            '\t\t<ObjectStyle Self="ObjectStyle/$ID/[Normal Text Frame]" Name="$ID/[Normal Text Frame]"><Properties><BasedOn type="string">$ID/[None]</BasedOn></Properties></ObjectStyle>\n'
            '\t</RootObjectStyleGroup>\n</idPkg:Styles>\n') % (NS, self.id(), self.id(), esc(self.default_font), self.styles_xml(), self.id())
        files["Resources/Preferences.xml"] = (XML_HEAD + '<idPkg:Preferences %s>\n'
            '\t<DocumentPreference PageHeight="%s" PageWidth="%s" PagesPerDocument="%d" FacingPages="false" DocumentBleedTopOffset="0" DocumentBleedBottomOffset="0" '
            'DocumentBleedInsideOrLeftOffset="0" DocumentBleedOutsideOrRightOffset="0" Intent="WebIntent" PageBinding="LeftToRight"/>\n'
            '\t<MarginPreference ColumnCount="1" ColumnGutter="12" Top="0" Bottom="0" Left="0" Right="0"/>\n'
            '\t<ViewPreference HorizontalMeasurementUnits="Points" VerticalMeasurementUnits="Points" RulerOrigin="SpreadOrigin" PointsPerInch="72"/>\n'
            '\t<TransparencyPreference BlendingSpace="RGB"/>\n</idPkg:Preferences>\n') % (NS, num(self.H), num(self.W), page_count)
        files["MasterSpreads/MasterSpread_%s.xml" % self.master] = (XML_HEAD + '<idPkg:MasterSpread %s>\n'
            '\t<MasterSpread Self="%s" Name="A-Parent" NamePrefix="A" BaseName="Parent" ShowMasterItems="true" PageCount="1" ItemTransform="1 0 0 1 0 0">\n'
            '\t\t<Page Self="%s" Name="A" AppliedMaster="n" GeometricBounds="0 0 %s %s" ItemTransform="1 0 0 1 0 %s"><MarginPreference ColumnCount="1" ColumnGutter="12" Top="0" Bottom="0" Left="0" Right="0"/></Page>\n'
            '\t</MasterSpread>\n</idPkg:MasterSpread>\n') % (NS, self.master, self.id(), num(self.H), num(self.W), num(-self.H / 2))
        return files

    def designmap(self, out_path, spreads, link_xml):
        # layers: the first one listed is the bottom one (Affinity order)
        layers = "\n".join('\t<Layer Self="%s" Name="%s" Visible="true" Locked="false" IgnoreWrap="false" ShowGuides="true" LockGuides="false" UI="true" Expendable="true" Printable="true"/>' % (i, esc(n))
                           for n, i in self.layers)
        title = self.title or os.path.splitext(os.path.basename(out_path))[0]
        return (XML_HEAD + '<?aid style="50" type="document" readerVersion="6.0" featureSet="257" product="16.0(1)" ?>\n'
                '<Document %s Self="d" StoryList="%s" Name="%s" ZeroPoint="0 0" ActiveLayer="%s">\n'
                '\t<idPkg:Graphic src="Resources/Graphic.xml"/>\n\t<idPkg:Fonts src="Resources/Fonts.xml"/>\n\t<idPkg:Styles src="Resources/Styles.xml"/>\n'
                '\t<idPkg:Preferences src="Resources/Preferences.xml"/>\n%s\n\t<idPkg:MasterSpread src="MasterSpreads/MasterSpread_%s.xml"/>\n%s\n'
                '\t<Section Self="%s" Length="%d" Name="" ContinueNumbering="false" IncludeSectionPrefix="false" PageNumberStart="1" Marker="" PageStart="%s" SectionPrefix=""/>\n'
                '%s\n</Document>\n') % (
            NS, " ".join(s for s, _ in self.stories), esc(title + ".indd"), self.layers[-1][1] if self.layers else "", layers, self.master,
            "\n".join('\t<idPkg:Spread src="Spreads/Spread_%s.xml"/>' % s for s, _, _ in spreads),
            self.id(), len(spreads), spreads[0][1] if spreads else "",
            "\n".join('\t<idPkg:Story src="Stories/Story_%s.xml"/>' % s for s, _ in self.stories) + ("\n" + "\n".join(link_xml) if link_xml else ""))
