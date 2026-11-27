import json

import pytest

from affinity_export_idml import affinity, cli


def fake_affinity(dump_data):
    """Stands in for run_js: answers like dump.js would."""
    def run(script):
        assert "function pickDoc()" in script
        lines = ["@@SPREAD %s %s" % (n, json.dumps(items)) for n, items in dump_data["spreads"].items()]
        lines.append("@@META " + json.dumps(dump_data["meta"]))
        return "\n".join(lines)
    return run


def test_dump_writes_json(tmp_path, dump_data):
    out = tmp_path / "doc.affinity.json"
    data = affinity.dump(str(out), "my-doc", run=fake_affinity(dump_data))
    assert set(data["spreads"]) == {"1", "2"}
    assert json.loads(out.read_text()) == data


def test_document_name_is_passed_as_json_literal(dump_data):
    seen = {}

    def run(script):
        seen["script"] = script
        return fake_affinity(dump_data)(script)
    affinity.dump("/dev/null", 'quote " test', run=run)
    assert 'const WANT_DOC = "quote \\" test";' in seen["script"]


def test_parse_dump_without_data_fails():
    with pytest.raises(affinity.AffinityError):
        affinity.parse_dump("Error: no document")


def test_export_pdf_moves_the_file(tmp_path):
    desktop_file = tmp_path / "_affinity_export_idml.pdf"
    desktop_file.write_bytes(b"%PDF-1.4")
    out = tmp_path / "result.pdf"
    affinity.export_pdf(str(out), run=lambda script: "@@PDF %s\n" % desktop_file)
    assert out.read_bytes() == b"%PDF-1.4" and not desktop_file.exists()


def test_cli_idml(tmp_path, dump_data, capsys):
    dump = tmp_path / "d.json"
    dump.write_text(json.dumps(dump_data))
    colors = tmp_path / "colors.json"
    colors.write_text(json.dumps({"#222222": "Ink"}))
    out = tmp_path / "out.idml"
    assert cli.main(["idml", str(dump), str(out), "--colors", str(colors), "--title", "Test"]) == 0
    assert out.exists()
    printed = capsys.readouterr().out
    assert "2 pages" in printed and "image not found" in printed


def test_cli_reports_unreachable_affinity(tmp_path, monkeypatch, capsys):
    def unreachable(script):
        raise affinity.AffinityError("cannot reach Affinity")
    monkeypatch.setattr(affinity, "run_js", unreachable)
    monkeypatch.setattr(cli, "dump", lambda out, doc: affinity.dump(out, doc, run=unreachable))
    assert cli.main(["dump", str(tmp_path / "x.json")]) == 1
    assert "cannot reach Affinity" in capsys.readouterr().err
