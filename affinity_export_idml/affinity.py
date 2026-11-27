"""Talking to Affinity (by Canva) through its built-in MCP server.

Affinity exposes an MCP server over SSE (Settings > enable MCP; default http://[::1]:6767/sse).
Scripts run inside Affinity with `execute_script`; their console output is the result.
Affinity may only write to the Desktop, so the PDF export goes there first and is then moved.
"""
import http.client
import json
import os
import queue
import re
import shutil
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
HOST, PORT = "::1", 6767
PROTOCOL = "2025-11-25"

# Prepended to every script: selects one of the open documents by part of its path or title.
PICK_DOC = """const {Document} = require('/document.js');
const WANT_DOC = %s;
function pickDoc() {
  if (!WANT_DOC) return Document.current;
  const hits = [];
  for (const d of Document.all)
    if (String(d.path || d.title || '').toLowerCase().includes(WANT_DOC.toLowerCase())) hits.push(d);
  if (hits.length !== 1) throw new Error('document "' + WANT_DOC + '": ' + hits.length + ' matches among the open documents');
  return hits[0];
}
"""


class AffinityError(RuntimeError):
    pass


def run_js(script, host=HOST, port=PORT):
    """Run a script inside Affinity and return its console output."""
    events = queue.Queue()

    def reader(resp):
        ev, data = None, []
        while True:
            line = resp.readline()
            if not line:
                events.put(("eof", None))
                return
            line = line.decode("utf-8").rstrip("\r\n")
            if line.startswith("event:"):
                ev = line[6:].strip()
            elif line.startswith("data:"):
                data.append(line[5:].lstrip())
            elif line == "":
                if data:
                    events.put((ev or "message", "\n".join(data)))
                ev, data = None, []

    try:
        c = http.client.HTTPConnection(host, port, timeout=900)
        c.request("GET", "/sse", headers={"Accept": "text/event-stream"})
        resp = c.getresponse()
    except OSError as e:
        raise AffinityError("cannot reach Affinity's MCP server on [%s]:%d – is Affinity running with MCP enabled? (%s)" % (host, port, e))
    threading.Thread(target=reader, args=(resp,), daemon=True).start()
    _, endpoint = events.get(timeout=30)
    next_id = [0]

    def rpc(method, params=None, notify=False):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        if not notify:
            next_id[0] += 1
            msg["id"] = next_id[0]
        p = http.client.HTTPConnection(host, port, timeout=120)
        p.request("POST", endpoint, body=json.dumps(msg), headers={"Content-Type": "application/json"})
        p.getresponse().read()
        if notify:
            return None
        while True:
            ev, d = events.get(timeout=1800)
            if ev == "eof":
                raise AffinityError("connection to Affinity closed")
            try:
                m = json.loads(d)
            except ValueError:
                continue
            if isinstance(m, dict) and m.get("id") == next_id[0]:
                if "error" in m:
                    raise AffinityError(json.dumps(m["error"]))
                return m["result"]

    rpc("initialize", {"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": {"name": "affinity-export-idml", "version": "1"}})
    rpc("notifications/initialized", notify=True)
    # the server requires the preamble to be read once per session
    rpc("tools/call", {"name": "read_sdk_documentation_topic", "arguments": {"filename": "preamble"}})
    res = rpc("tools/call", {"name": "execute_script", "arguments": {"script": script}})
    return "\n".join(i["text"] for i in res.get("content", []) if i["type"] == "text")


def parse_dump(text):
    """Turn the console output of dump.js into {"meta": ..., "spreads": {"1": [...], ...}}."""
    spreads, meta = {}, {}
    for line in text.splitlines():
        if line.startswith("@@SPREAD "):
            _, n, js = line.split(" ", 2)
            spreads[n] = json.loads(js)
        elif line.startswith("@@META "):
            meta = json.loads(line[7:])
    if not spreads:
        raise AffinityError("no document data received:\n" + text[:2000])
    return {"meta": meta, "spreads": spreads}


def dump(out, document=None, run=run_js):
    """Read an open Affinity document (the front one, or the one matching `document`) into a JSON file."""
    with open(os.path.join(HERE, "dump.js"), encoding="utf-8") as f:
        js = PICK_DOC % json.dumps(document or "") + f.read()
    data = parse_dump(run(js))
    with open(out, "w", encoding="utf-8") as f:
        json.dump(data, f)
    return data


EXPORT_PDF_JS = """
const {FileExportOptions} = require('/document.js');
const {Application} = require('/application.js');
const names = []; FileExportOptions.enumeratePresetNames(n => { names.push(n); return 0; });
// the preset "PDF (for export)" – its name depends on the UI language
const preset = names.find(n => /^PDF \\((for|für|pour|para|per) (export|exportación|exportar|l'export|l’export|esportazione)\\)$/i.test(n))
  || names.find(n => /^PDF/.test(n) && !/X-|EPUB/.test(n));
const path = Application.userDesktopPath + '/_affinity_export_idml.pdf';
pickDoc().export(path, FileExportOptions.createWithPresetName(preset));
console.log('@@PDF ' + path);
"""


def export_pdf(out, document=None, run=run_js):
    """Let Affinity export the document as PDF (used as reference for --reference-pdf and for checking)."""
    text = run(PICK_DOC % json.dumps(document or "") + EXPORT_PDF_JS)
    m = re.search(r"@@PDF (.+)", text)
    if not m:
        raise AffinityError("PDF export failed:\n" + text[:2000])
    shutil.move(m.group(1).strip(), out)
    return out
