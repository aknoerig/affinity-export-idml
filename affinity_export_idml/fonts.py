"""Font metrics (optional, needs fontTools)."""
import os
import sys

_CAP = {}


def font_dirs():
    if sys.platform == "darwin":
        return [os.path.expanduser("~/Library/Fonts"), "/Library/Fonts", "/System/Library/Fonts"]
    if os.name == "nt":
        return [os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"),
                os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Windows", "Fonts")]
    return [os.path.expanduser("~/.fonts"), os.path.expanduser("~/.local/share/fonts"), "/usr/share/fonts", "/usr/local/share/fonts"]


def cap_ratio(postscript_name, dirs=None):
    """Height of the capital "H" relative to the em, for an installed font.

    Affinity puts the first baseline of a top-aligned frame at this height. Layout apps differ in
    what they use for "cap height" (DesignCraft reads it from the OS/2 table, which can differ by
    several percent), so the converter writes it as a fixed first-baseline offset instead.
    Returns None if fontTools is missing or the font is not found.
    """
    if postscript_name in _CAP:
        return _CAP[postscript_name]
    _CAP[postscript_name] = None
    try:
        from fontTools.ttLib import TTFont
        from fontTools.pens.boundsPen import BoundsPen
    except ImportError:
        return None
    for d in dirs or font_dirs():
        for root, _, files in os.walk(d):
            for f in files:
                if not f.lower().endswith((".ttf", ".otf")):
                    continue
                try:
                    t = TTFont(os.path.join(root, f), lazy=True)
                    if str(t["name"].getDebugName(6)) != postscript_name:
                        continue
                    gs = t.getGlyphSet()
                    pen = BoundsPen(gs)
                    gs[t.getBestCmap()[ord("H")]].draw(pen)
                    _CAP[postscript_name] = pen.bounds[3] / t["head"].unitsPerEm
                    return _CAP[postscript_name]
                except Exception:
                    continue
    return None
