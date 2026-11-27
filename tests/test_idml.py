import os
import zipfile

import pytest

from affinity_export_idml.idml import Writer, axis_rect, curve_paths, file_uri, iou, vertical_justification


def build(tmp_path, data, **kw):
    out = tmp_path / "out.idml"
    report = Writer(data, **kw).build(str(out))
    return str(out), report


def frames_by_text(idml):
    """{first text of the story: TextFrame element}"""
    texts = {}
    for name, root in idml.stories().items():
        story = root.find("Story")
        texts[story.get("Self")] = "".join(c.text or "" for c in story.iter("Content"))
    out = {}
    for sp in idml.spreads():
        for tf in sp.iter("TextFrame"):
            out[texts[tf.get("ParentStory")]] = tf
    return out


def test_package_is_valid_idml(tmp_path, dump_data, open_idml):
    out, report = build(tmp_path, dump_data)
    with zipfile.ZipFile(out) as z:
        first = z.infolist()[0]
        assert first.filename == "mimetype" and first.compress_type == zipfile.ZIP_STORED
        assert z.read("mimetype") == b"application/vnd.adobe.indesign-idml-package"
    idml = open_idml(out)  # every XML part parses
    dm = idml.xml["designmap.xml"]
    for el in dm:
        src = el.get("src")
        if src:
            assert src in idml.names, src
    assert report["pages"] == 2 and report["stories"] == 5


def test_page_size_from_dpi(tmp_path, dump_data, open_idml):
    for dpi, width in ((96, 2560), (600, 16000), (400, 10666.666666666666)):
        data = dict(dump_data, meta=dict(dump_data["meta"], dpi=dpi, w=width, h=width * 9 / 16))
        out, _ = build(tmp_path, data)
        pref = open_idml(out).xml["Resources/Preferences.xml"].find("DocumentPreference")
        assert float(pref.get("PageWidth")) == pytest.approx(1920)
        assert float(pref.get("PageHeight")) == pytest.approx(1080)


def test_layers_in_affinity_order(tmp_path, dump_data, open_idml):
    out, _ = build(tmp_path, dump_data)
    layers = [l.get("Name") for l in open_idml(out).xml["designmap.xml"].iter("Layer")]
    assert layers == ["Background", "Images", "Lines", "Text"]  # first = bottom


def test_paragraph_styles_and_overrides(tmp_path, dump_data, open_idml):
    out, report = build(tmp_path, dump_data)
    idml = open_idml(out)
    styles = {s.get("Name"): s for s in idml.xml["Resources/Styles.xml"].iter("ParagraphStyle")}
    assert {"Body", "Tab", "Note", "Unused"} <= set(styles)
    body = styles["Body"]
    assert body.get("PointSize") == "24" and body.get("FillColor") == "Color/#222222"
    assert body.find("Properties/AppliedFont").text == "TestSans"
    assert body.find("Properties/Leading").text == "30"
    # only the red run carries a colour override
    overrides = [c.get("FillColor") for c in idml.all("CharacterStyleRange") if c.get("FillColor")]
    assert overrides == ["Color/#cc0000"]
    # the paragraph style default font is the most used family, not a hard-coded one
    none = styles["$ID/[No paragraph style]"]
    assert none.find("Properties/AppliedFont").text == "TestSans"


def test_text_links_keep_the_paragraph_style(tmp_path, dump_data, open_idml):
    out, report = build(tmp_path, dump_data, text_links={"+1 555 0100": "tel:+15550100"})
    idml = open_idml(out)
    sources = idml.all("HyperlinkTextSource")
    assert len(sources) == 1
    assert "".join(c.text for c in sources[0].iter("Content")) == "+1 555 0100"
    # regression: the link name must not replace the paragraph style
    for psr in idml.all("ParagraphStyleRange"):
        assert not psr.get("AppliedParagraphStyle").startswith("ParagraphStyle/Link")
    dests = [d.get("DestinationURL") for d in idml.xml["designmap.xml"].iter("HyperlinkURLDestination")]
    assert dests == ["tel:+15550100"]
    assert report["links"] == 1


def test_digits_with_slash_do_not_break(tmp_path, dump_data, open_idml):
    out, _ = build(tmp_path, dump_data)
    nobreak = ["".join(c.text for c in r.iter("Content")) for r in open_idml(out).all("CharacterStyleRange") if r.get("NoBreak") == "true"]
    assert nobreak == ["2021/22"]


def test_vertical_justification_and_rotation(tmp_path, dump_data, open_idml):
    out, _ = build(tmp_path, dump_data)
    frames = frames_by_text(open_idml(out))
    vj = {t: f.find("TextFramePreference").get("VerticalJustification") for t, f in frames.items()}
    assert vj["Call +1 555 0100 since 2021/22Second paragraph"] == "TopAlign"
    assert vj["A · Tab"] == "CenterAlign"
    assert vj["Simplified drawing."] == "BottomAlign"
    # rotated tab keeps its rotation; text frames are positioned in page coordinates (spread origin at the page centre)
    assert frames["A · Tab"].get("ItemTransform") == "0 -1 1 0 1868 -273"
    assert frames["Page two"].get("ItemTransform") == "1 0 0 1 0 -540"


def test_vertical_justification_rules():
    m = [1, 0, 0, 1, 0, 0]
    box = [0, 0, 100, 100]
    assert vertical_justification({"text": "x", "ink": [0, 0, 50, 20]}, box, m) == "TopAlign"
    assert vertical_justification({"text": "x", "ink": [0, 40, 50, 60]}, box, m) == "CenterAlign"
    assert vertical_justification({"text": "x", "ink": [0, 70, 50, 99]}, box, m) == "BottomAlign"
    assert vertical_justification({"text": "x", "ink": [0, 50, 50, 75]}, box, m) == "BottomAlign"  # empty last paragraph
    assert vertical_justification({"text": " ", "ink": [0, 40, 50, 60]}, box, m) == "TopAlign"
    assert vertical_justification({"text": "x", "ink": None}, box, m) == "TopAlign"


def test_multi_stop_gradient_becomes_strips(tmp_path, dump_data, open_idml):
    out, _ = build(tmp_path, dump_data)
    idml = open_idml(out)
    strips = [r for sp in idml.spreads() for r in sp.iter("Rectangle") if r.get("Name", "").startswith("Shade")]
    assert [r.get("Name") for r in strips] == ["Shade 1/2", "Shade 2/2"]
    for r in strips:
        stops = r.findall("TransparencySetting/GradientFeatherSetting/OpacityGradientStop")
        assert len(stops) == 2
    first = [s.get("Opacity") for s in strips[0].iter("OpacityGradientStop")]
    assert first == ["40", "0"]
    anchors = [p.get("Anchor") for p in strips[1].iter("PathPointType")]
    assert anchors == ["0 540", "1920 540", "1920 1080", "0 1080"]


def test_line_and_fills(tmp_path, dump_data, open_idml):
    out, report = build(tmp_path, dump_data, colors={"#f6f4ef": "Paper warm"})
    idml = open_idml(out)
    line = next(l for sp in idml.spreads() for l in sp.iter("GraphicLine"))
    assert line.get("StrokeWeight") == "1" and line.get("StrokeColor") == "Color/#dcd6cc"
    names = [c.get("Name") for c in idml.xml["Resources/Graphic.xml"].iter("Color")]
    assert "Paper warm" in names
    bg = next(r for sp in idml.spreads() for r in sp.iter("Rectangle") if r.get("Name") == "Page background")
    assert bg.get("FillColor") == "Color/Paper warm"


def test_images_are_linked_and_scaled(tmp_path, dump_data, open_idml):
    img_dir = tmp_path / "pictures"
    (img_dir / "sub").mkdir(parents=True)
    (img_dir / "sub" / "photo.png").write_bytes(b"\x89PNG")
    out, report = build(tmp_path, dump_data, search=[str(img_dir)])
    image = open_idml(out).all("Image")[0]
    assert image.get("ItemTransform") == "2 0 0 2 100 50"  # 200 px -> 400 pt wide, cropped by the frame
    link = image.find("Link").get("LinkResourceURI")
    assert link.startswith("file:") and link.endswith("/pictures/sub/photo.png")
    assert report["missing"] == []


def test_missing_and_ambiguous_images(tmp_path, dump_data):
    _, report = build(tmp_path, dump_data)
    assert report["missing"] == [("1", "Picture: photo", "photo.png")]
    for d in ("a", "b"):
        (tmp_path / d).mkdir()
        (tmp_path / d / "photo.png").write_bytes(b"x")
    _, report = build(tmp_path, dump_data, search=[str(tmp_path / "a"), str(tmp_path / "b")])
    assert report["missing"] == [] and "found 2 times" in report["warnings"][0]
    # an explicit mapping wins and silences the warning
    _, report = build(tmp_path, dump_data, search=[str(tmp_path)], images={"Picture: photo": str(tmp_path / "b" / "photo.png")})
    assert report["warnings"] == []


def test_geometry_helpers():
    assert axis_rect([{"closed": True, "bz": [[0, 0, 0, 0, 10, 0, 10, 0], [10, 0, 10, 0, 10, 5, 10, 5],
                                               [10, 5, 10, 5, 0, 5, 0, 5], [0, 5, 0, 5, 0, 0, 0, 0]]}]) == [0, 0, 10, 5]
    assert axis_rect([{"closed": False, "bz": [[0, 0, 0, 0, 10, 0, 10, 0]]}]) is None
    pts = curve_paths([{"closed": False, "bz": [[0, 0, 1, 1, 2, 2, 3, 3]]}])[0]["pts"]
    assert pts == [(0, 0, 0, 0, 1, 1), (3, 3, 2, 2, 3, 3)]
    assert iou([0, 0, 10, 10], [0, 0, 10, 10]) == 1
    assert iou([0, 0, 10, 10], [20, 20, 30, 30]) == 0
    assert file_uri("/a b/%c.jpg") == "file:/a%20b/%25c.jpg"


def test_deterministic_output(tmp_path, dump_data):
    a, _ = build(tmp_path, dump_data)
    data_a = {n: zipfile.ZipFile(a).read(n) for n in zipfile.ZipFile(a).namelist()}
    os.remove(a)
    b, _ = build(tmp_path, dump_data)
    data_b = {n: zipfile.ZipFile(b).read(n) for n in zipfile.ZipFile(b).namelist()}
    assert data_a == data_b
