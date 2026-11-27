import pytest

fitz = pytest.importorskip("pymupdf")

from affinity_export_idml import reference_pdf  # noqa: E402
from affinity_export_idml.idml import Writer  # noqa: E402


@pytest.fixture
def ref_pdf(tmp_path):
    """A 1920 x 1080 pt reference PDF like Affinity would export it for the test dump."""
    doc = fitz.open()
    doc.new_page(width=1920, height=1080)
    doc.new_page(width=1920, height=1080)
    p1 = doc[0]
    p1.draw_line((100, 650), (900, 650), color=(0.6, 0.59, 0.55), width=1)   # a paragraph rule
    p1.draw_line((100, 400), (900, 400), color=(0.86, 0.84, 0.8), width=1)   # the line object of the dump
    p1.insert_text((100, 518), "Call +1 555 0100 since 2021/22", fontsize=24)  # first baseline 18 pt below the frame top
    p1.insert_link({"kind": fitz.LINK_GOTO, "from": fitz.Rect(100, 500, 600, 560), "page": 1})
    p1.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(100, 100, 500, 300), "uri": "https://example.com"})
    p1.insert_link({"kind": fitz.LINK_GOTO, "from": fitz.Rect(100, 500, 600, 500), "page": 1})  # empty duplicate
    path = tmp_path / "ref.pdf"
    doc.save(str(path))
    return str(path)


def test_extra_lines_skip_known_objects(ref_pdf, dump_data):
    lines = reference_pdf.extra_lines(ref_pdf, dump_data["spreads"], 1920)
    assert list(lines) == ["1"]
    (box, color, weight), = lines["1"]
    assert box == pytest.approx((100, 650, 900, 650)) and weight == pytest.approx(1)


def test_links_ignore_empty_areas(ref_pdf):
    links = reference_pdf.links(ref_pdf, 1920)["1"]
    assert [(kind, target) for _, kind, target in links] == [("page", 2), ("url", "https://example.com")]


def test_text_lines(ref_pdf):
    (text, x, y, size), = reference_pdf.text_lines(ref_pdf, 1920)["1"]
    assert text.startswith("call+1555") and y == pytest.approx(518) and size == pytest.approx(24)


def test_writer_uses_reference_pdf(tmp_path, ref_pdf, dump_data, open_idml):
    out = str(tmp_path / "out.idml")
    report = Writer(dump_data, reference_pdf=ref_pdf).build(out)
    idml = open_idml(out)
    # paragraph rule added as a line on the top layer
    rules = [l for sp in idml.spreads() for l in sp.iter("GraphicLine") if l.get("Name") == "Paragraph rule (from PDF)"]
    assert len(rules) == 1
    top_layer = [l.get("Self") for l in idml.xml["designmap.xml"].iter("Layer")][-1]
    assert rules[0].get("ItemLayer") == top_layer
    # link on the text frame (glyphs inside the link area) and on the picture frame (area match)
    dm = idml.xml["designmap.xml"]
    sources = {s.get("SourcePageItem") for s in dm.iter("HyperlinkPageItemSource")}
    frames = {e.get("Self"): e.tag for sp in idml.spreads() for e in sp.find("Spread") if e.get("Self") in sources}
    assert sorted(frames.values()) == ["Rectangle", "TextFrame"]
    assert [d.get("DestinationURL") for d in dm.iter("HyperlinkURLDestination")] == ["https://example.com"]
    assert len(list(dm.iter("HyperlinkPageDestination"))) == 1
    assert report["links"] == 2 and report["warnings"] == []
    # exact first baseline from the PDF
    tf = next(tf for sp in idml.spreads() for tf in sp.iter("TextFrame") if tf.find("TextFramePreference").get("MinimumFirstBaselineOffset") == "18")
    assert tf.find("TextFramePreference").get("FirstBaselineOffset") == "FixedHeight"
