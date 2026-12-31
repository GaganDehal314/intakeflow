/* The layouts board (board.py): documents in groups by their printed form, read by rules, corrected by people.
 *
 * It runs in two places. In the app it loads /api/layouts and saves every approved change there. As one page to show
 * around, the data is inside the page and changes last until it is loaded again. Rules run in the browser (zones.js),
 * so a person sees what a new rule does to every document before approving it.
 * Text from documents only ever becomes text nodes, and styles are set by property: the app allows no inline code. */
'use strict';
(() => {
  const Z = Zones, $ = (id) => document.getElementById(id);
  const $app = $('app'), inside = $('data');
  let D, S, L, docs, score, past = [], view = { doc: null, tab: 'values', open: null, picked: null, mixed: false, only: false }, canEdit = true;

  function h(tag, props, ...kids) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(props || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
      else if (k === 'class') el.className = v;
      else if (k === 'value') el.value = v;
      else if (k === 'checked') el.checked = true;
      else if (k === 'css') for (const [p, x] of Object.entries(v)) el.style.setProperty(p, x);
      else el.setAttribute(k, v === true ? '' : v);
    }
    for (const c of kids.flat(4)) if (c !== null && c !== undefined && c !== false) el.append(c);
    return el;
  }
  const clone = (x) => JSON.parse(JSON.stringify(x));
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many || one + 's'}`;
  const sum = (a) => a.reduce((x, y) => x + y, 0);
  const pct = (a, b) => (b ? (a === b ? '100%' : `${Math.min(99.9, Math.round((1000 * a) / b) / 10)}%`) : 'nothing to read');

  function toast(text, bad) {
    const t = h('div', { class: 'toast' + (bad ? ' err' : '') }, text);
    $('toasts').append(t);
    setTimeout(() => t.remove(), bad ? 8000 : 4000);
  }

  async function api(path, json) {
    const r = await fetch(Side.at(path), { method: json ? 'PUT' : 'GET', headers: { 'X-Requested-With': 'intakeflow', ...(json ? { 'Content-Type': 'application/json' } : {}) }, body: json ? JSON.stringify(json) : undefined });
    const body = (r.headers.get('content-type') || '').includes('json') ? await r.json() : null;
    if (r.status === 401) location.href = '/';
    if (!r.ok) throw new Error((body && typeof body.detail === 'string' && body.detail) || `The server answered ${r.status}`);
    return body;
  }

  // ---- values and rules in words

  const spec = (path) => (path.startsWith('header.') ? D.specs.header[path.slice(7)] : D.specs.line[path.split('.')[2]]);
  const fieldOf = (path) => path.split('.').at(-1);
  const labelOf = (path) => (path.startsWith('header.') ? spec(path).label : `Line ${+path.split('.')[1] + 1}: ${spec(path).label}`);
  const at = (reading, path) => { const p = path.split('.'); return p[0] === 'header' ? reading.header[p[1]] : (reading.lines[p[1]] || {})[p[2]]; };
  const option = (v) => { const t = String(v).replaceAll('_', ' '); return t[0].toUpperCase() + t.slice(1); };

  function show(v, sp) {
    if (Z.empty(v)) return '';
    if (sp.type === 'boolean') return v ? 'Yes' : 'No';
    if (sp.type === 'enum') return option(v);
    if (sp.type === 'address') return [v.name, v.line1, v.line2, [v.city, [v.state, v.postal_code].filter(Boolean).join(' ')].filter(Boolean).join(', ')].filter(Boolean).join(', ');
    if (sp.type === 'number' || sp.type === 'integer') return Number(v).toLocaleString('en-US');
    return String(v);
  }

  const nth = (i) => (i < 0 ? 'last' : ['first', 'second', 'third'][i]);
  function howText(how, sp) {
    const [k, a] = how;
    return { like: `a number like ${a}`, num: a ? `the ${nth(a)} number there` : '', packs: 'the number in brackets', date: a === 'mdy' ? 'a date, month first' : 'a date, day first', hazmat: `from the dangerous goods text (${{ 1: 'UN number', 2: 'class', 3: 'packing group' }[a]})`,
      digits: `the ${nth(a)} group of digits`, hazname: 'the name of the goods', noparen: 'without what stands in brackets', paren: 'what stands in brackets', first: 'the first word', last: 'the last word', rest: 'without the first word', address: 'as an address',
      mark: 'when it is marked' }[k] || '';
  }
  function placeText(p, sp) {
    if (p.kind === 'tick') return sp.type === 'boolean' ? `Yes when the box at “${p.options[0][1].toLowerCase()}” is marked` : `The marked box: ${p.options.map((o) => option(o[0])).join(', ')}`;
    if (p.kind === 'box') return 'At its fixed place on the page';
    if (p.kind === 'below') return `Below “${p.shown}”`;
    return p.x0 === p.end ? `After “${p.shown}”` : `On the row of “${p.shown}”`;
  }
  function ruleText(lay, path) {
    const f = fieldOf(path), sp = spec(path);
    if (path.startsWith('header.')) {
      const r = lay.rules.header[f];
      return r ? [placeText(r.place, sp), r.place.kind !== 'tick' && howText(r.how, sp)].filter(Boolean).join(', ') : null;
    }
    const c = lay.rules.table && lay.rules.table.fields[f];
    return c ? [`Column “${heading(lay, c)}”`, howText(c.how, sp)].filter(Boolean).join(', ') : null;
  }
  function heading(lay, c) {
    const first = docs[lay.first], t = lay.rules.table;
    const words = first ? first.rows.flat().filter((w) => w[1] >= c.x0 && w[1] < c.x1 && Z.mid(w) > t.at[1] - 8 && Z.mid(w) < t.y0 - 1).map((w) => w[0]) : [];
    return words.join(' ') || `${Math.round(c.x0)} to ${Math.round(c.x1)}`;
  }
  const taughtText = (t) => {
    const sp = D.specs.header[t.field] || D.specs.line[t.field], v = show(t.value, sp);
    return { says: `When the page says “${t.text}”, ${sp.label} is ${v}`, blank: `When nothing is found, ${sp.label} is ${v}`, means: `“${t.text}” means ${v} in ${sp.label}` }[t.kind];
  };

  // ---- reading every document with the rules as they are

  const layoutOf = (d, state) => state.layouts.find((l) => l.id === d.layout);
  function measure(state, only) {
    const out = {};
    for (const d of D.docs) {
      const lay = layoutOf(d, state);
      if (!lay || (only && !only(d))) continue;
      const reading = Z.read(D.specs, lay.rules, state.shared, d.rows);
      out[d.id] = { reading, ok: Z.compare(D.specs, Z.plain(reading), d.known) };
    }
    return out;
  }
  const right = (m) => sum(Object.values(m).map((x) => Object.values(x.ok).filter(Boolean).length));
  const all = (m) => sum(Object.values(m).map((x) => Object.keys(x.ok).length));
  const wrongOf = (d) => Object.entries(score[d.id] ? score[d.id].ok : {}).filter(([p, ok]) => !ok && !(p in (S.fixes[d.id] || {}))).map(([p]) => p);
  const members = (id) => D.docs.filter((d) => d.layout === id);

  function adopt(state) {
    S = state;
    L = Object.fromEntries(S.layouts.map((l) => [l.id, l]));
    docs = Object.fromEntries(D.docs.map((d) => [d.id, d]));
    score = measure(S);
  }

  async function commit(state, what, quiet) {
    const before = right(score), old = S;
    adopt(state);
    if (what) S.history.push({ at: '', by: '', what, before, after: right(score) });
    if (!inside) {
      try { adopt((await api(`/api/layouts/${encodeURIComponent(D.type)}`, S)).state); } catch (e) { adopt(old); toast(e.message, true); render(); return false; }
    } else { S.version += 1; }
    past.push(clone(old));
    render();
    if (!quiet) toast(what);
    return true;
  }
  async function undo() {
    const old = past.pop();
    if (!old) return;
    const kept = past;
    if (await commit({ ...old, version: S.version }, null, true)) toast('Undone');
    past = kept;
    render();
  }

  // ---- the first screen: the groups

  const image = (d) => d.image || Side.at(`/api/layouts/pages/${d.id}.png`);
  const thumb = (d, first) => h('span', { class: 'thumb' + (first ? ' first' : ''), 'data-id': d.id }, h('img', { src: image(d), alt: '', loading: 'lazy' }));

  function overview() {
    const ok = right(score), n = all(score), groups = S.layouts.filter((l) => members(l.id).length), loose = D.docs.filter((d) => !d.layout || !L[d.layout]);
    const gaps = sum(Object.values(score).map((x) => Object.entries(x.ok).filter(([p, good]) => !good && Z.empty((at(x.reading, p) || {}).value)).length));
    const clean = D.docs.filter((d) => score[d.id] && !wrongOf(d).length).length;
    const taught = S.shared.length + sum(S.layouts.map((l) => [...l.rules.taught.filter((t) => t.at), ...Object.values(l.rules.header).filter((r) => r.taught), ...Object.values((l.rules.table || {}).fields || {}).filter((r) => r.taught)].length));
    const board = h('section', { class: 'groups' + (view.mixed ? ' mixed' : ''), 'aria-label': 'Groups' });
    if (view.mixed) board.append(h('div', { class: 'pile' }, [...D.docs].sort((a, b) => (Z.norm(a.id) < Z.norm(b.id) ? -1 : 1)).map((d) => thumb(d))));
    else for (const l of groups) {
      const ds = members(l.id), m = ds.map((d) => score[d.id]), g = sum(m.map((x) => Object.values(x.ok).filter(Boolean).length)), t = sum(m.map((x) => Object.keys(x.ok).length)), look = ds.filter((d) => wrongOf(d).length).length;
      board.append(h('a', { class: 'group', href: `#layout-${l.id.slice(1)}` },
        h('span', { class: 'gh' }, h('b', {}, l.name), h('span', {}, plural(ds.length, 'document'))),
        h('span', { class: 'thumbs' }, ds.map((d) => thumb(d, d.id === l.first))),
        h('span', { class: 'bar' }, h('i', { css: { width: `${(100 * g) / (t || 1)}%` } })),
        h('span', { class: 'gf' }, h('span', {}, `${pct(g, t)} read right by rules`), h('span', { class: look ? 'look' : 'fine' }, look ? `${look} to look at` : 'All right'))));
    }
    const flip = () => {
      const was = Object.fromEntries([...document.querySelectorAll('.thumb')].map((e) => [e.dataset.id, e.getBoundingClientRect()]));
      view.mixed = !view.mixed;
      render();
      if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
      for (const e of document.querySelectorAll('.thumb')) {
        const a = was[e.dataset.id], b = e.getBoundingClientRect();
        if (a && e.animate) e.animate([{ transform: `translate(${a.left - b.left}px,${a.top - b.top}px) scale(${a.width / b.width})` }, { transform: 'none' }], { duration: 700, easing: 'cubic-bezier(.2,.7,.2,1)' });
      }
    };
    return h('main', { class: 'over' },
      h('div', { class: 'head' }, h('div', {}, h('h1', {}, D.docs.length ? `${plural(D.docs.length, 'document')}, ${plural(groups.length, 'layout')}` : 'No documents yet'),
        h('p', { class: 'mut' }, D.docs.length ? 'Grouped by the printed form alone. Who sent a document is never used.' : 'Add documents and let them be read once. They appear here in groups.')),
      h('div', { class: 'row' }, D.types.length > 1 && !inside && h('select', { 'aria-label': 'Document type', id: 'type', onchange: (e) => load(e.target.value) }, D.types.map((t) => h('option', { value: t.name, selected: t.name === D.type }, t.label))),
        D.docs.length > 1 && h('button', { onclick: flip, id: 'mix' }, view.mixed ? 'Group by layout' : 'Mix them up'))),
      D.docs.length > 0 && h('dl', { class: 'figures' },
        h('div', {}, h('dt', {}, 'Values read right by rules'), h('dd', { id: 'right' }, pct(ok, n), h('small', {}, ` ${ok.toLocaleString('en-US')} of ${n.toLocaleString('en-US')}`)), h('dd', { class: 'sub' }, `${gaps} not read, ${n - ok - gaps} read wrong`)),
        h('div', {}, h('dt', {}, 'Documents with every value right'), h('dd', {}, clean, h('small', {}, ` of ${D.docs.length}`))),
        h('div', {}, h('dt', {}, 'Rules taught by people'), h('dd', { id: 'taught' }, taught))),
      board,
      loose.length > 0 && h('section', { class: 'card pad' }, h('h2', {}, `${plural(loose.length, 'document')} in no group`), h('p', { class: 'mut' }, 'The form is not clear enough, or the scan has no readable text. A person decides; nothing is guessed.'),
        h('ul', { class: 'loose' }, loose.map((d) => h('li', {}, thumb(d), h('span', {}, h('b', {}, d.name), h('small', {}, d.match === 'unreadable' ? 'No text could be read from this page' : `Closest layout matches ${Math.round(d.score * 100)}%`)),
          canEdit && d.match !== 'unreadable' && groups.length > 0 && h('select', { 'aria-label': `Layout of ${d.name}`, onchange: async (e) => { const s2 = clone(S); s2.placed[d.id] = e.target.value; if (await commit(s2, `${d.name} belongs to ${L[e.target.value].name}`) && !inside) load(D.type); } },
            h('option', { value: '' }, 'Choose its layout…'), groups.map((l) => h('option', { value: l.id }, l.name))))))),
      h('div', { class: 'two' },
        h('section', { class: 'card pad' }, h('h2', {}, 'Rules for all layouts'), S.shared.length ? taughtList(S.shared, null) : h('p', { class: 'mut' }, 'None yet. Open a group, correct a value and choose “All layouts” to add the first one.')),
        h('section', { class: 'card pad' }, h('div', { class: 'head tight' }, h('h2', {}, 'What people taught'), past.length > 0 && h('button', { class: 'small', onclick: undo }, 'Undo the last change')),
          S.history.length ? h('ol', { class: 'history' }, [...S.history].reverse().slice(0, 12).map((e) => h('li', {}, h('span', {}, e.what), h('small', {}, e.after !== e.before ? `${e.before.toLocaleString('en-US')} → ${e.after.toLocaleString('en-US')} values right` : 'No reading changed', e.by && `, ${e.by}`)))) : h('p', { class: 'mut' }, 'Nothing yet. Every approved correction is listed here with what it changed.'))),
      h('details', { class: 'card pad how' }, h('summary', {}, 'How this works'),
        h('ol', {}, h('li', {}, 'Pages are compared by the words printed on the form and where they stand. Names and addresses are left out of the comparison, and a tilted scan is straightened first.'),
          h('li', {}, 'One document per layout is read by the model and checked by a person. The first rules are drawn from that one document.'),
          h('li', {}, 'Rules read every other document of the layout. The same page gives the same answer every time.'),
          h('li', {}, 'A correction becomes a rule for this layout or for all of them, is tried on every document with known values, and counts only once a person approves it.'),
          h('li', {}, 'A mistake on the paper itself never becomes a rule. The value stays as printed and the question goes to a person.')),
        h('p', { class: 'mut' }, inside ? 'These are made-up sample documents, so the right answers are known and the share read right can be shown. Changes last until this page is loaded again.' : 'Values are compared with the entry of each document as it stands now. This page releases nothing: approving a document stays where it is.')));
  }

  function taughtList(list, lay) {
    return h('ul', { class: 'taught' }, list.map((t) => h('li', {}, h('span', {}, taughtText(t)), canEdit && h('button', { class: 'plain small', 'aria-label': `Remove: ${taughtText(t)}`, onclick: () => {
      const s2 = clone(S), from = lay ? s2.layouts.find((l) => l.id === lay.id).rules : s2;
      if (lay) from.taught = from.taught.filter((x) => x.id !== t.id); else from.shared = from.shared.filter((x) => x.id !== t.id);
      commit(s2, `Removed: ${taughtText(t)}`);
    } }, 'Remove'))));
  }

  // ---- one layout: its documents, the page, the values

  function layoutPage(lay) {
    const ds = members(lay.id), d = docs[view.doc] && docs[view.doc].layout === lay.id ? docs[view.doc] : ds.find((x) => wrongOf(x).length) || ds[0];
    if (view.doc !== d.id) Object.assign(view, { doc: d.id, open: null, picked: null });
    const list = h('nav', { class: 'list', 'aria-label': 'Documents of this layout' }, ds.map((x) => {
      const n = wrongOf(x).length, asks = (S.paper[x.id] || []).filter((q) => !q.done).length;
      return h('button', { class: x === d ? 'on' : '', 'aria-current': x === d ? 'true' : null, onclick: () => { Object.assign(view, { doc: x.id, open: null, picked: null }); render(); } },
        h('b', {}, x.name), h('small', { class: n ? 'look' : 'fine' }, x.id === lay.first ? 'Example, ' : '', n ? `${plural(n, 'value')} to look at` : 'all right', asks ? ', question open' : ''));
    }));
    const name = h('input', { class: 'name', id: 'name', value: lay.name, maxlength: 80, 'aria-label': 'Name of this layout', disabled: !canEdit, onchange: (e) => { const v = e.target.value.trim(); if (v && v !== lay.name) { const s2 = clone(S); s2.layouts.find((l) => l.id === lay.id).name = v; commit(s2, `${lay.name} is now called ${v}`); } } });
    return h('main', { class: 'wide one' },
      h('div', { class: 'bar1' }, h('a', { href: '#', class: 'btn small' }, 'All layouts'), name, h('span', { class: 'mut' }, `${plural(ds.length, 'document')}. This page matches the form ${Math.round(100 * Math.min(1, d.score))}%.`),
        past.length > 0 && h('button', { class: 'small', onclick: undo }, 'Undo the last change')),
      h('div', { class: 'cols' }, list, pageView(d, lay), h('section', { class: 'side', 'aria-label': 'Values and rules' },
        h('div', { class: 'tabs', role: 'tablist' }, [['values', 'Values'], ['rules', 'Rules of this layout']].map(([k, t]) => h('button', { role: 'tab', 'aria-selected': String(view.tab === k), class: view.tab === k ? 'on' : '', onclick: () => { view.tab = k; render(); } }, t))),
        view.tab === 'values' ? values(d, lay) : rulesTab(lay))));
  }

  const spot = (d, w) => { // a word of the example's frame, back on the scanned page
    const [a, b, c, p, q, r] = d.fit, f = (x, y) => [a * x + b * y + c, p * x + q * y + r];
    const [x0, y0] = f(w[1], w[2]), [x1, y1] = f(w[3], w[4]);
    return [x0, y0, x1, y1];
  };

  function pageView(d, lay) {
    const box = h('div', { class: 'page' }), img = h('img', { src: image(d), alt: `Page of ${d.name}`, draggable: 'false' });
    const layer = h('div', { class: 'layer' }), m = score[d.id];
    const words = d.rows.flat();
    const draw = () => {
      const tall = (612 * img.naturalHeight) / img.naturalWidth;
      if (!tall) return;
      layer.replaceChildren();
      const place = (el, [x0, y0, x1, y1]) => { Object.assign(el.style, { left: `${(100 * x0) / 612}%`, top: `${(100 * y0) / tall}%`, width: `${(100 * (x1 - x0)) / 612}%`, height: `${(100 * (y1 - y0)) / tall}%` }); layer.append(el); };
      const read = new Map();
      for (const [p, ok] of Object.entries(m.ok)) for (const w of (at(m.reading, p) || { words: [] }).words) if (!read.has(w) || !ok) read.set(w, ok);
      const lit = new Set(view.picked ? view.picked : view.open && at(m.reading, view.open) ? at(m.reading, view.open).words : []);
      for (const w of words) {
        const c = lit.has(w) ? 'lit' : read.has(w) ? (read.get(w) ? 'ok' : 'bad') : '';
        place(h('button', { class: `w ${c}`, tabindex: '-1', 'aria-label': w[0], onclick: () => { if (drawn) return; pick([w]); } }), spot(d, w));
      }
      if (view.scroll) { const e = layer.querySelector('.lit'); if (e && box.scrollHeight > box.clientHeight) e.scrollIntoView({ block: 'center', behavior: 'smooth' }); view.scroll = false; }
    };
    let from = null, drawn = false;
    const pick = (ws) => {
      if (!canEdit) return;
      if (!view.open) { // a click on a read word opens its value; a click on other text starts a new one
        const hit = Object.keys(m.ok).find((p) => (at(m.reading, p) || { words: [] }).words.some((w) => ws.includes(w)));
        view.open = hit || null; view.picked = hit ? null : ws; view.fresh = !hit;
      } else { view.picked = view.picked && ws.length === 1 && view.picked.length ? (view.picked.includes(ws[0]) ? view.picked.filter((w) => w !== ws[0]) : [...view.picked, ws[0]]) : ws; view.edit = view.edit || !!view.open; view.typed = null; }
      view.tab = 'values';
      if (view.picked && !view.picked.length) view.picked = null;
      render();
    };
    layer.addEventListener('pointerdown', (e) => { if (e.pointerType === 'touch') return; from = [e.clientX, e.clientY]; drawn = false; });
    const area = h('div', { class: 'area', hidden: true });
    layer.addEventListener('pointermove', (e) => {
      if (!from || Math.hypot(e.clientX - from[0], e.clientY - from[1]) < 6) return;
      drawn = true;
      const r = layer.getBoundingClientRect();
      area.hidden = false;
      if (!area.parentNode) layer.append(area);
      Object.assign(area.style, { left: `${Math.min(e.clientX, from[0]) - r.left}px`, top: `${Math.min(e.clientY, from[1]) - r.top}px`, width: `${Math.abs(e.clientX - from[0])}px`, height: `${Math.abs(e.clientY - from[1])}px` });
    });
    layer.addEventListener('pointerup', () => {
      if (from && drawn) {
        const r = layer.getBoundingClientRect(), k = 612 / r.width, a = area.getBoundingClientRect(), f = [(a.left - r.left) * k, (a.top - r.top) * k, (a.right - r.left) * k, (a.bottom - r.top) * k];
        const ws = words.filter((w) => { const [x0, y0, x1, y1] = spot(d, w), x = (x0 + x1) / 2, y = (y0 + y1) / 2; return x > f[0] && x < f[2] && y > f[1] && y < f[3]; });
        area.remove();
        if (ws.length) { view.picked = null; pick(ws); }
      }
      from = null; setTimeout(() => { drawn = false; });
    });
    img.addEventListener('load', draw);
    box.append(h('div', { class: 'sheet' }, img, layer));
    if (img.complete) queueMicrotask(draw);
    return h('section', { class: 'paper', 'aria-label': 'The page' }, h('p', { class: 'key' }, h('span', { class: 'k ok' }, 'Read by a rule'), h('span', { class: 'k bad' }, 'Differs from the entry'), h('span', { class: 'mut' }, 'Click a word, or drag over several.')), box);
  }

  function values(d, lay) {
    const m = score[d.id], fixes = S.fixes[d.id] || {}, wrong = wrongOf(d), out = [];
    const row = (p) => {
      const sp = spec(p), got = at(m.reading, p) || { value: null, words: [] }, fixed = p in fixes, ok = m.ok[p], known = at({ header: d.known.header, lines: d.known.lines }, p);
      const state = fixed ? 'ok' : ok === undefined ? 'none' : ok ? 'ok' : 'bad';
      const toggle = () => { Object.assign(view, { open: view.open === p ? null : p, picked: null, edit: false, fresh: false, typed: null, scroll: true }); render(); };
      return h('li', { class: `v ${state}` + (view.open === p ? ' open' : ''), 'data-path': p },
        h('button', { class: 'vb', 'aria-expanded': String(view.open === p), onclick: toggle },
          h('span', { class: 'vl' }, labelOf(p)), h('span', { class: 'vv' }, show(fixed ? fixes[p] : got.value, sp) || (got.problem ? 'Not read' : 'Nothing found')),
          h('span', { class: 'vs' }, fixed ? 'Corrected' : { ok: 'Right', bad: 'Look', none: '' }[state])),
        view.open === p && detail(d, lay, p, got, known, state));
    };
    const heads = Object.keys(D.specs.header).map((f) => `header.${f}`).filter((p) => p in m.ok && (spec(p).type !== 'boolean' || !m.ok[p] || at(m.reading, p).value));
    const n = Math.max(m.reading.lines.length, d.known.lines.length);
    out.push(h('div', { class: 'row filter' }, h('label', { class: 'check' }, h('input', { type: 'checkbox', id: 'only', checked: view.only, onchange: (e) => { view.only = e.target.checked; render(); } }), `Only what needs a look (${wrong.length})`)));
    if (view.picked && !view.open) out.push(newValue(d, lay));
    out.push(paper(d));
    const pickRows = (ps) => ps.filter((p) => !view.only || wrong.includes(p) || view.open === p).map(row);
    const top = pickRows(heads);
    if (top.length) out.push(h('ul', { class: 'vals' }, top));
    for (let i = 0; i < n; i++) {
      const ps = Object.keys(D.specs.line).map((f) => `lines.${i}.${f}`).filter((p) => p in m.ok && (spec(p).type !== 'boolean' || !m.ok[p] || (at(m.reading, p) || {}).value)), rs = pickRows(ps);
      if (rs.length) out.push(h('h3', { class: 'lh' }, `Line ${i + 1}`), h('ul', { class: 'vals' }, rs));
    }
    if (view.only && !wrong.length) out.push(h('p', { class: 'empty' }, h('b', {}, 'Every value is right'), 'Nothing on this document needs a look.'));
    const loose = Z.leftover(lay.rules, lay.labels, d.rows, m.reading).filter((r) => r.map((w) => Z.norm(w[0])).join('').length > 3);
    if (loose.length && !view.open && !view.picked) out.push(h('section', { class: 'loosewords' }, h('h3', {}, 'Printed here, but no rule reads it'), h('div', { class: 'row' }, loose.slice(0, 12).map((r) => h('button', { class: 'small', disabled: !canEdit, onclick: () => { Object.assign(view, { picked: r, open: null, fresh: true, scroll: true }); render(); } }, r.map((w) => w[0]).join(' ').slice(0, 60))))));
    return h('div', { class: 'vwrap' }, out);
  }

  function detail(d, lay, p, got, known, state) {
    const sp = spec(p), t = got.rule && (got.by === 'layout' ? lay.rules.taught : S.shared).find((x) => x.id === got.rule), text = t ? taughtText(t) : ruleText(lay, p);
    return h('div', { class: 'detail' },
      h('p', {}, h('small', {}, 'Rule'), text || 'No rule reads this yet.', text && h('span', { class: 'chip' }, t && got.by === 'all' ? 'All layouts' : 'This layout')),
      got.problem && h('p', { class: 'mut' }, `The rule ${got.problem}.`),
      state === 'bad' && !Z.empty(known) && h('p', {}, h('small', {}, inside ? 'Right answer' : 'In the entry'), show(known, sp)),
      state === 'bad' && Z.empty(known) && h('p', { class: 'mut' }, inside ? 'Nothing should be read here.' : 'The entry has nothing here.'),
      canEdit && (view.edit ? feedback(d, lay, p, got, known) : h('div', { class: 'row' },
        h('button', { class: state === 'bad' ? 'primary small' : 'small', id: 'misread', onclick: () => { view.edit = true; view.typed = null; view.pickKey = null; render(); } }, 'We read it wrong'),
        h('button', { class: 'small', onclick: () => { ask(d, p, `${labelOf(p)} on ${d.name} reads “${show(got.value, sp) || 'nothing'}”. Is that right?`); } }, 'The paper is wrong'))));
  }

  function newValue(d, lay) {
    const free = Object.keys(D.specs.header).map((f) => `header.${f}`), text = view.picked.map((w) => w[0]).join(' ');
    return h('div', { class: 'detail new' }, h('p', {}, h('small', {}, 'Text on the page'), `“${text}”`),
      h('label', { class: 'field' }, 'Which value is this?', h('select', { id: 'which', onchange: (e) => { if (e.target.value) { Object.assign(view, { open: e.target.value, edit: true, fresh: false, typed: null }); render(); } } },
        h('option', { value: '' }, 'Choose…'), free.map((p) => h('option', { value: p }, labelOf(p))))),
      h('button', { class: 'plain small', onclick: () => { view.picked = null; render(); } }, 'It is not needed'));
  }

  // ---- a correction, and the rules it could become

  const typedValue = (sp, text) => {
    const t = text.trim();
    if (!t) return null;
    if (sp.type === 'number' || sp.type === 'integer') { const n = Z.nums(t)[0]; return n === undefined ? undefined : n; }
    if (sp.type === 'date') return Z.day(t, 'mdy') || undefined;
    if (sp.type === 'address') return Z.address(t.split('\n')) || undefined;
    return t;
  };
  const asText = (v, sp) => (Z.empty(v) ? '' : sp.type === 'address' ? [v.name, v.line1, v.line2, `${v.city}, ${v.state} ${v.postal_code}`].filter(Boolean).join('\n') : String(v));

  function spots(d, sp, v) { // where a value is printed: the words a rule could point at
    if (Z.empty(v) || sp.type === 'boolean') return [];
    const out = [], want = Z.norm(sp.type === 'address' ? v.name || v.line1 : v).replaceAll('3RD', 'THIRD');
    d.rows.forEach((row, r) => row.forEach((w, i) => {
      if (sp.type === 'number' || sp.type === 'integer') { if (Z.nums(w[0]).some((x) => Math.abs(x - v) < 1e-6)) out.push([w]); return; }
      if (sp.type === 'date') { for (const n of [1, 2, 3]) if (i + n <= row.length && Z.day(row.slice(i, i + n).map((x) => x[0]).join(' '), 'mdy') === v) { out.push(row.slice(i, i + n)); break; } return; }
      let got = '';
      for (let j = i; j < row.length; j++) {
        got += Z.norm(row[j][0]);
        if (got && got === want) {
          const block = row.slice(i, j + 1);
          if (sp.type === 'address') for (const next of d.rows.slice(r + 1, r + 7)) { const part = next.filter((x) => Math.abs(x[1] - w[1]) < 6 || (x[1] > w[1] && x[1] < w[1] + 170)); if (part.length && Math.abs(part[0][1] - w[1]) < 6 && Z.mid(part[0]) - Z.mid(block.at(-1)) < 32 && !(block.map((x) => Z.norm(x[0])).join('').includes(v.postal_code || '#'))) block.push(...part); }
          out.push(block); break;
        }
        if (!want.startsWith(got)) break;
      }
    }));
    return out;
  }

  function offers(d, lay, p, got, v, phrase) {
    const sp = spec(p), f = fieldOf(p), out = [], id = `${f}-${Date.now().toString(36)}`, others = members(lay.id).filter((x) => x.id !== d.id).map((x) => x.rows), swaps = Z.swapsFor(f, lay.rules.taught, S.shared);
    const own = (s2) => s2.layouts.find((l) => l.id === lay.id).rules;
    const taught = (t) => (s2, scope) => { const list = scope === 'all' ? s2.shared : own(s2).taught; const same = list.findIndex((x) => x.kind === t.kind && x.field === t.field && (t.kind === 'blank' || Z.norm(x.text) === Z.norm(t.text))); if (same >= 0) list.splice(same, 1); list.push({ ...t, at: new Date().toISOString() }); };
    const word = String(got.text || '').replace(/[\d.,]/g, ' ').trim();
    if (sp.type === 'enum' && v && word && word.length < 24 && Z.norm(word)) out.push({ key: 'means', text: `“${word}” means ${show(v, sp)}`, wide: true, apply: taught({ id, kind: 'means', field: f, text: word, value: v }) });
    if (sp.type !== 'boolean' && !Z.empty(v)) {
      const seen = new Set();
      for (const ws of view.picked ? [view.picked] : spots(d, sp, v)) {
        const r = p.startsWith('lines.') ? Z.columnFrom(sp, lay.rules.table, d.rows, ws, v, swaps, others) : Z.ruleFrom(sp, d.rows, ws, v, lay.labels, swaps, new Set(lay.rules.fixed), others);
        if (!r) continue;
        const text = p.startsWith('lines.') ? [`Read the column “${heading(lay, r)}”`, howText(r.how, sp)].filter(Boolean).join(', ') : [placeText(r.place, sp), howText(r.how, sp)].filter(Boolean).join(', ');
        if (seen.has(text) || seen.size > 3) continue;
        seen.add(text);
        out.push({ key: `place${seen.size}`, text: `Read it from another place: ${text[0].toLowerCase()}${text.slice(1)}`, wide: false, apply: (s2) => { const rules = own(s2); if (p.startsWith('lines.')) rules.table.fields[f] = { ...r, taught: true }; else rules.header[f] = { ...r, taught: true }; rules.open = rules.open.filter((x) => x !== f); } });
      }
    }
    if (p.startsWith('header.') && phrase && (sp.type === 'boolean' || sp.type === 'enum') && v !== null && v !== undefined) out.push({ key: 'says', text: `When the page says “${phrase}”, it is ${show(v, sp)}`, wide: true, apply: taught({ id, kind: 'says', field: f, text: phrase, value: v }) });
    if (!Z.empty(v) && Z.empty(got.value) && !Z.norm(got.text || '') && sp.type !== 'boolean') out.push({ key: 'blank', text: `When nothing is found here, it is ${show(v, sp)}`, wide: true, apply: taught({ id, kind: 'blank', field: f, text: '', value: v }) });
    out.push({ key: 'once', text: 'Correct only this document, make no rule', once: true, apply: (s2) => { (s2.fixes[d.id] = s2.fixes[d.id] || {})[p] = v; } });
    return out;
  }

  /* What a change does to every document whose values are known. A gap filled with a wrong value counts as harm: a gap is seen, a wrong value is not.
   * A value a person corrected on one document stands whatever a rule reads there, so it does not count. */
  function trial(change, scope, lay) {
    const s2 = clone(S);
    change.apply(s2, scope);
    const only = scope === 'all' ? null : (d) => d.layout === lay.id, now = measure(s2, only), better = [], worse = [];
    for (const [id, x] of Object.entries(now)) {
      let up = 0, down = 0;
      for (const k of new Set([...Object.keys(x.ok), ...Object.keys(score[id].ok)])) { if (k in (S.fixes[id] || {})) continue; const a = score[id].ok[k] !== false, b = x.ok[k] !== false, was = at(score[id].reading, k), is = at(x.reading, k); if (!a && b) up++; else if (!b && (a || (Z.empty(was && was.value) && !Z.empty(is && is.value)))) down++; }
      if (up) better.push([docs[id], up]);
      if (down) worse.push([docs[id], down]);
    }
    return { state: s2, tried: Object.keys(now).length, better, worse };
  }

  const guess = (d, p) => { // a phrase on this page that could settle a yes or no
    const key = fieldOf(p).split('_')[0], text = Z.plainText(d.rows.flat().map((w) => w[0]).join(' ')).toLowerCase();
    return text.includes(key) ? key : '';
  };

  function feedback(d, lay, p, got, known) {
    const sp = spec(p), box = h('div', { class: 'feedback' });
    if (view.typed === null || view.typed === undefined) {
      const picked = view.picked && view.picked.length ? groupRows(view.picked) : null;
      const from = picked && (sp.type === 'enum' ? sp.options.find((o) => Z.norm(picked).includes(Z.norm(o))) : picked);
      view.typed = from || (sp.type === 'boolean' ? String(known !== undefined ? !!known : !got.value) : asText(known, sp));
      view.phrase = sp.type === 'boolean' ? guess(d, p) : '';
      view.pickKey = null; view.scope = null;
    }
    const again = () => { box.replaceChildren(...build()); };
    const build = () => {
      const v = sp.type === 'boolean' ? view.typed === 'true' : sp.type === 'enum' ? view.typed || null : typedValue(sp, view.typed);
      const input = sp.type === 'boolean' ? h('select', { id: 'value', onchange: (e) => { view.typed = e.target.value; view.pickKey = null; again(); } }, ['true', 'false'].map((x) => h('option', { value: x, selected: view.typed === x }, x === 'true' ? 'Yes' : 'No')))
        : sp.type === 'enum' ? h('select', { id: 'value', onchange: (e) => { view.typed = e.target.value; view.pickKey = null; again(); } }, ['', ...sp.options].map((x) => h('option', { value: x, selected: view.typed === x }, x ? option(x) : 'Nothing')))
          : h(sp.type === 'address' ? 'textarea' : 'input', { id: 'value', rows: 3, onchange: (e) => { view.typed = e.target.value; view.pickKey = null; again(); } });
      if (sp.type !== 'boolean' && sp.type !== 'enum') input.value = view.typed;
      const list = v === undefined ? [] : offers(d, lay, p, got, v, view.phrase.trim());
      if (!view.pickKey) { // the first rule that helps and harms nothing; without one, this document alone
        const good = list.find((o) => { if (o.once) return true; const x = trial(o, 'layout', lay); return !x.worse.length && x.better.some(([y]) => y.id === d.id); });
        view.pickKey = good ? good.key : null;
      }
      const pick = list.find((o) => o.key === view.pickKey) || list[0];
      const scope = !pick || pick.once ? 'doc' : view.scope === 'all' && pick.wide ? 'all' : 'layout';
      const t = pick && !pick.once ? trial(pick, scope, lay) : null, helps = t && t.better.some(([x]) => x.id === d.id), names = (xs) => xs.slice(0, 4).map(([x]) => x.name).join(', ') + (xs.length > 4 ? ` and ${xs.length - 4} more` : '');
      return [
        h('label', { class: 'field' }, 'What is the right value?', input), v === undefined && h('p', { class: 'note' }, { address: 'Write the name, the street, and the city with state and ZIP code on three lines.', date: 'Write the date as month/day/year.' }[sp.type] || 'This is not a number.'),
        sp.type === 'boolean' && h('label', { class: 'field' }, 'Which words on the page say so?', h('input', { id: 'phrase', value: view.phrase, placeholder: 'For example: call before delivery', onchange: (e) => { view.phrase = e.target.value; view.pickKey = null; again(); } })),
        list.length > 0 && h('fieldset', {}, h('legend', {}, 'How should this be handled from now on?'), list.map((o) => h('label', { class: 'check' }, h('input', { type: 'radio', name: 'offer', value: o.key, checked: o === pick, onchange: () => { view.pickKey = o.key; again(); } }), h('span', {}, o.text)))),
        pick && !pick.once && h('fieldset', { class: 'scope' }, h('legend', {}, 'Where does it hold?'), [['layout', lay.name], ['all', 'All layouts']].map(([k, text]) => h('label', { class: 'check' }, h('input', { type: 'radio', name: 'scope', value: k, checked: scope === k, disabled: k === 'all' && !pick.wide, onchange: () => { view.scope = k; again(); } }), h('span', {}, text, k === 'all' && !pick.wide && h('small', {}, ' A place belongs to one form'))))),
        t && h('div', { class: 'trial' + (t.worse.length ? ' stop' : ''), role: 'status' }, h('b', {}, `Tried on ${plural(t.tried, 'document')}`),
          h('p', {}, t.better.length ? `${turn(sum(t.better.map((x) => x[1])), 'right')}: ${names(t.better)}` : 'No value turns right.'), t.worse.length ? h('p', {}, `${plural(sum(t.worse.map((x) => x[1])), 'value')} would turn wrong: ${names(t.worse)}. This rule cannot be approved for that scope.`) : h('p', {}, 'No value turns wrong.'),
          !helps && !t.worse.length && h('p', {}, 'It does not correct this document.')),
        pick && h('div', { class: 'row' }, h('button', { class: 'primary', id: 'approve', disabled: !!t && (t.worse.length > 0 || t.better.length === 0), onclick: (e) => {
          e.target.disabled = true;
          const s2 = t ? t.state : clone(S);
          if (!t) pick.apply(s2);
          Object.assign(view, { edit: false, picked: null, typed: null });
          commit(s2, t ? `${spec(p).label} in ${scope === 'all' ? 'all layouts' : lay.name}: ${/^[“]/.test(pick.text) ? pick.text : pick.text[0].toLowerCase() + pick.text.slice(1)}` : `${labelOf(p)} corrected on ${d.name} only`);
        } }, t ? 'Approve this rule' : 'Correct this document'), h('button', { onclick: () => { Object.assign(view, { edit: false, picked: null, typed: null }); render(); } }, 'Cancel')),
      ].filter(Boolean);
    };
    again();
    return box;
  }
  const turn = (n, how) => `${plural(n, 'value')} ${n === 1 ? 'turns' : 'turn'} ${how}`;
  const groupRows = (ws) => { const rows = []; for (const w of [...ws].sort((a, b) => Z.mid(a) - Z.mid(b))) { if (rows.length && Z.mid(w) - Z.mid(rows.at(-1)[0]) < 6) rows.at(-1).push(w); else rows.push([w]); } return rows.map((r) => r.sort((a, b) => a[1] - b[1]).map((w) => w[0]).join(' ')).join('\n'); };

  // ---- the paper itself

  function ask(d, path, text, action = 'ask') {
    const s2 = clone(S);
    (s2.paper[d.id] = s2.paper[d.id] || []).push({ field: path, text: text.slice(0, 500), action, done: false });
    Object.assign(view, { edit: false });
    commit(s2, action === 'ask' ? `Question to the sender about ${d.name}. The value stays as printed.` : `${d.name}: accepted as printed`);
  }

  function paper(d) {
    const notes = S.paper[d.id] || [], open = d.flags.filter((f) => !notes.some((q) => q.text === f.text)), number = Object.keys(D.specs.header).find((k) => k.endsWith('_number')), mine = number && d.known.header[number];
    const twins = mine ? D.docs.filter((x) => x.id !== d.id && Z.norm(x.known.header[number] || '') === Z.norm(mine)) : [];
    if (!notes.length && !open.length && !twins.length) return null;
    const settle = (i, change) => { const s2 = clone(S); Object.assign(s2.paper[d.id][i], change); commit(s2, `${d.name}: question closed`); };
    return h('section', { class: 'paperbox' }, h('h3', {}, 'About the paper itself'), h('p', { class: 'mut' }, 'Read as printed. These never become a reading rule.'),
      open.map((f) => h('div', { class: 'q' }, h('p', {}, f.text), canEdit && h('div', { class: 'row' }, h('button', { class: 'small', onclick: () => ask(d, f.field, f.text) }, 'Ask the sender'), h('button', { class: 'small', onclick: () => ask(d, f.field, f.text, 'accept') }, 'Accept as printed')))),
      notes.map((q, i) => h('div', { class: 'q' }, h('p', {}, q.text), h('div', { class: 'row' }, h('span', { class: 'chip ' + (q.done || q.action === 'accept' ? 'ok' : 'warning') }, q.action === 'accept' ? 'Accepted as printed' : q.done ? 'Answered' : 'Waiting for the sender'),
        canEdit && q.action === 'ask' && !q.done && h('button', { class: 'small', onclick: () => settle(i, { done: true }) }, 'Answer received'),
        q.action === 'ask' && !q.done && h('button', { class: 'plain small', onclick: () => navigator.clipboard.writeText(`About ${d.name}: ${q.text}\nPlease confirm the right value or send a corrected copy.`).then(() => toast('Question copied'), () => toast('Copying is not allowed here', true)) }, 'Copy the question')))),
      twins.map((x) => {
        const diff = Object.keys(Z.compare(D.specs, d.known, x.known)).filter((k) => !Z.compare(D.specs, d.known, x.known)[k]);
        return h('div', { class: 'q' }, h('p', {}, `Another copy with the number ${mine} came in. `, diff.length ? `It differs in: ${diff.map(labelOf).join(', ')}.` : 'Every value is the same.'), h('button', { class: 'small', onclick: () => { Object.assign(view, { doc: x.id, open: null, picked: null }); if (x.layout !== d.layout) location.hash = `layout-${x.layout.slice(1)}`; else render(); } }, 'Open the other copy'));
      }));
  }

  // ---- the rules of one layout

  function rulesTab(lay) {
    const rows = [...Object.keys(D.specs.header).map((f) => `header.${f}`), ...(lay.rules.table ? Object.keys(D.specs.line).map((f) => `lines.0.${f}`) : [])].map((p) => [p, ruleText(lay, p)]);
    const some = rows.filter(([, t]) => t), first = docs[lay.first];
    return h('div', { class: 'vwrap' },
      h('p', { class: 'mut' }, `Drawn from one document${first ? `, ${first.name}` : ''}, then corrected by people. These rules win over the ones for all layouts.`),
      h('h3', {}, 'Taught by people, and abbreviations'), lay.rules.taught.length ? taughtList(lay.rules.taught, lay) : h('p', { class: 'mut' }, 'None yet.'),
      h('h3', {}, 'Where each value stands'), h('dl', { class: 'rules' }, some.map(([p, t]) => [h('dt', {}, spec(p).label), h('dd', {}, t)])),
      h('h3', {}, 'No rule yet'), h('p', { class: 'mut' }, `${rows.filter(([, t]) => !t).map(([p]) => spec(p).label).join(', ') || 'None'}. A value appears here when the example had nothing in that place.`));
  }

  // ---- start

  function render() {
    const m = /^#layout-(\d+)$/.exec(location.hash), lay = m && L[`L${m[1]}`], keep = document.querySelector('.side'), top = keep ? keep.scrollTop : 0, page = document.querySelector('.page'), ptop = page ? page.scrollTop : 0, list = document.querySelector('.list'), ltop = list ? list.scrollTop : 0, focus = document.activeElement && document.activeElement.id;
    $app.replaceChildren(
      h('header', { class: 'top' }, h(inside ? 'span' : 'a', { class: 'brand', href: inside ? null : Side.at('/') }, 'IntakeFlow'), inside ? h('span', { class: 'mut' }, D.title) : h('nav', { 'aria-label': 'Main' }, h('a', { href: Side.at('/') }, 'Approve'), h('a', { href: Side.at('/layouts'), class: 'on', 'aria-current': 'page' }, 'Layouts')),
        h('span', { class: 'who' }, inside && h('span', {}, 'Made-up sample documents'))),
      lay && members(lay.id).length ? layoutPage(lay) : overview());
    const side = document.querySelector('.side'), pg = document.querySelector('.page'), li = document.querySelector('.list');
    if (side) side.scrollTop = top;
    if (pg && !view.scroll) pg.scrollTop = ptop;
    if (li) li.scrollTop = ltop;
    if (focus && $(focus)) $(focus).focus({ preventScroll: true });
  }
  async function load(type) {
    const got = await api('/api/layouts' + (type ? `?type=${encodeURIComponent(type)}` : ''));
    canEdit = got.can_edit;
    D = got; past = [];
    adopt(D.state);
    render();
  }
  window.addEventListener('hashchange', () => { if (!D) return; Object.assign(view, { doc: null, open: null, picked: null, tab: 'values', mixed: false }); render(); window.scrollTo(0, 0); });
  if (inside) { D = JSON.parse(inside.textContent); adopt(D.state); render(); } else { Side.load(); load(new URLSearchParams(location.search).get('type')).catch((e) => $app.replaceChildren(h('div', { class: 'empty' }, h('b', {}, 'This page could not be shown'), e.message))); }
})();
