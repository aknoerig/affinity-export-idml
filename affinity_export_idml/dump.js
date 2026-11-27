// Reads the whole document structure from Affinity and prints it as JSON lines.
// Runs inside Affinity via the MCP `execute_script` tool. affinity.py prepends `pickDoc()`
// (document selection) before running it.
//
// Output (stdout):
//   @@SPREAD <n> <json array of nodes>   one line per spread, nodes in depth-first order
//   @@META <json>                        page size, dpi, title, path
//
// All geometry is converted to points (1/72 in) using the document dpi.
const doc = pickDoc();
const K = 72 / doc.dpi;  // document units -> points (96 dpi: 0.75, 600 dpi: 0.12)

function hex(c) { const r = c.rgba8; return '#' + [r.r, r.g, r.b].map(v => v.toString(16).padStart(2, '0')).join(''); }
function ev(o) { try { return (o && typeof o === 'object' && 'value' in o) ? o.value : o; } catch (e) { return null; } }

function fillOf(fd) {
  try {
    if (!fd) return null;
    const f = fd.fill; const t = String(fd.fillType || f.fillType);
    if (t.includes('Solid') || f.colour) { if (f.colour) return { k: 'solid', c: hex(f.colour), a: +f.colour.alpha }; }
    if (f.gradient) {
      const stops = [];
      for (const s of f.gradient.stops) {
        try { stops.push({ pos: s.position, mid: s.midpoint, c: hex(s.colour), a: +s.colour.alpha }); }
        catch (e) { stops.push({ raw: JSON.stringify(s) }); }
      }
      let tr = null; try { tr = fd.transform.data; } catch (e) {}
      return { k: 'grad', type: ev(f.gradientFillType), stops, xf: tr, scaleWithObject: fd.isScaleWithObject };
    }
    return { k: 'other', t };
  } catch (e) { return { k: 'err', e: e.message }; }
}

function box(b) { return [b.x * K, b.y * K, (b.x + b.width) * K, (b.y + b.height) * K]; }
function matrix(t) { const d = t.data; return [0, 1, 2, 3, 4, 5].map(i => +d[i]); }

// Bezier segments in spread points. baseToSpreadTransform includes the node's own transform
// (e.g. lines moved or scaled after creation); localToSpreadTransform would not.
function curves(n) {
  const out = [];
  try {
    const pc = n.polyCurve.clone(); pc.transform(n.baseToSpreadTransform);
    for (let i = 0; i < pc.curveCount; i++) {
      const c = pc.at(i); const bz = [];
      for (const b of c.beziers) bz.push([b.start.x * K, b.start.y * K, b.c1.x * K, b.c1.y * K, b.c2.x * K, b.c2.y * K, b.end.x * K, b.end.y * K]);
      out.push({ closed: c.isClosed, bz });
    }
  } catch (e) { return { err: e.message }; }
  return out;
}

// isLineStyleVisible is unreliable (often undefined), so only hasPenFill is checked
function stroke(n) {
  try {
    if (!n.hasPenFill) return null;
    return { fill: fillOf(n.penFillDescriptor), w: +n.lineWeight, wpt: +n.lineWeightPts, cap: ev(n.lineCap), join: ev(n.lineJoin),
             type: ev(n.lineType), align: ev(n.strokeAlignment) };
  } catch (e) { return { err: e.message }; }
}

// Character attributes. Sizes and leading are in document units (converted later).
function glyph(g) {
  const f = g.font; let fill = null; try { fill = fillOf(g.brushFill); } catch (e) {}
  return { ps: f.postscriptName, fam: f.familyName, sty: f.traitsName, sz: +g.height, tr: +g.characterSpacing, fill,
           caps: ev(g.capsType), ul: ev(g.underlineType), bs: +g.baselineAdvance, sx: +g.scaleX, sy: +g.scaleY,
           lo: ev(g.leadingOverrideType), al: +g.absoluteLeading, ss: ev(g.superSubType), cs: g.styleName };
}

function para(p) {
  return { al: ev(p.alignXType), lt: ev(p.leadingType), abl: +p.absoluteLeading, li: +p.leftIndent, ri: +p.rightIndent,
           fi: +p.firstLineIndent, sb: +p.spaceBefore, sa: +p.spaceAfter, st: p.styleName, kwn: +p.keepWithNext, hy: p.isAutoHyphenate };
}

// Text as runs of identical character attributes plus paragraph attributes per paragraph
function textOf(n) {
  const st = n.story; const r = n.storyRange; const t = String(n.text);
  const runs = []; let last = '';
  for (let i = 0; i < t.length; i++) {
    const g = glyph(st.getGlyphAtts(r.begin + i)); const s = JSON.stringify(g);
    if (s !== last) { runs.push({ i, g }); last = s; }
  }
  const paras = []; let start = 0;
  for (let i = 0; i <= t.length; i++) {
    if (i === t.length || t[i] === '\r' || t[i] === '\n' || t[i] === ' ') {
      paras.push({ i: start, p: para(st.getParagraphAtts(r.begin + Math.min(start, Math.max(t.length - 1, 0)))) });
      start = i + 1;
    }
  }
  return { text: t, runs, paras };
}

let si = 0;
for (const s of doc.spreads) {
  si++;
  const items = [];
  (function walk(n, layer, depth) {
    const nm = n.constructor.name; let o = null;
    const common = () => ({
      t: nm, d: n.userDescription || '', layer, depth, box: box(n.spreadBaseBox),
      lbox: (() => { const b = n.baseBox; return [b.x, b.y, b.x + b.width, b.y + b.height]; })(),
      bxf: matrix(n.baseToSpreadTransform), op: +n.globalOpacity, vis: n.isVisible,
    });
    try {
      if (nm === 'FrameTextNode') {
        o = common(); Object.assign(o, textOf(n));
        // ink = visible glyph area (clipped to the frame); used to infer vertical justification
        try { o.ink = box(n.getExactSpreadVisibleBox()); } catch (e) { o.ink = null; }
        try { o.bfill = n.hasBrushFill ? fillOf(n.brushFillDescriptor) : null; } catch (e) {}
      } else if (nm === 'ShapeNode' || nm === 'PolyCurveNode') {
        o = common(); o.shape = n.shapeType ? String(n.shapeType) : null; o.pf = !!n.pictureFrameEnabled;
        o.fill = n.hasBrushFill ? fillOf(n.brushFillDescriptor) : null; o.stroke = stroke(n); o.curves = curves(n);
      } else if (nm === 'ImageNode') {
        o = common(); o.path = n.imageFilePath; o.px = [n.rasterWidth, n.rasterHeight];
      } else if (nm === 'EmbeddedDocumentNode') {
        o = common(); o.path = n.imageFilePath;
      } else if (nm === 'ContainerNode') {
        o = { t: nm, d: n.userDescription || '', layer, depth, box: box(n.spreadBaseBox), op: +n.globalOpacity, vis: n.isVisible };
      }
    } catch (e) { o = { t: nm, err: e.message, d: n.userDescription || '', layer, depth }; }
    if (o) { o.id = items.length; items.push(o); }
    // top-level containers of a spread are its layers
    const L = (depth === 1 && nm === 'ContainerNode') ? (n.userDescription || '') : layer;
    for (const c of n.children) walk(c, L, depth + 1);
  })(s, '', 0);
  console.log('@@SPREAD ' + si + ' ' + JSON.stringify(items));
}
{
  const s0 = [...doc.spreads][0].spreadBaseBox;
  console.log('@@META ' + JSON.stringify({ w: s0.width, h: s0.height, dpi: doc.dpi, title: String(doc.title || ''), path: String(doc.path || ''), pages: si }));
}
