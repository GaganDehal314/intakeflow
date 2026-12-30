/* The reader of zones.py, in the browser: what a rule gives, shown before it is saved.
 *
 * Same functions, same order, same names as the Python, minus the first learning of a layout, which only the server does.
 * tests/test_zones.py runs both over every sample document and compares. Change them together. */
'use strict';
const Zones = (() => {
  const ADDRESS = ['name', 'attention', 'line1', 'line2', 'city', 'state', 'postal_code', 'country', 'phone'];
  const MONTHS = ['JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC'];
  const MARKS = new Set(['X', 'XX', 'V', '✓', '✔', '☒', '☑']);
  const norm = (s) => String(s).toUpperCase().replace(/[^A-Z0-9]/g, '');
  const empty = (v) => v === null || v === undefined || v === '' || (typeof v === 'object' && !Object.values(v).some(Boolean));
  const mid = (w) => (w[2] + w[4]) / 2;
  const strip = (s, chars) => { let a = 0, b = s.length; while (a < b && chars.includes(s[a])) a++; while (b > a && chars.includes(s[b - 1])) b--; return s.slice(a, b); };
  const marked = (s) => MARKS.has(strip(s, ' .|[]()').toUpperCase());
  const one = (s) => s.split(/\s+/).filter(Boolean).join(' ');

  function same(kind, a, b) {
    if (kind === 'boolean') return !!a === !!b;
    if (empty(a) || empty(b)) return empty(a) && empty(b);
    if (kind === 'address') return typeof a === 'object' && typeof b === 'object' && ADDRESS.every((p) => norm(a[p] || '') === norm(b[p] || ''));
    if (kind === 'number' || kind === 'integer') return Math.abs(Number(a) - Number(b)) < 1e-6;
    return norm(a) === norm(b);
  }

  // ---- printed text -> value

  const nums = (text) => [...text.matchAll(/\d{1,3}(?:\s?,\s?\d{3})+(?!\d)(?:\.\d+)?|\d+(?:\.\d+)?/g)].map((m) => Number(m[0].replace(/[,\s]/g, '')));

  function day(text, order) {
    const t = text.toUpperCase();
    let y, mo, d, m = /(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})/.exec(t);
    if (m) [y, mo, d] = [+m[1], +m[2], +m[3]];
    else if ((m = /(\d{1,2})\s?[-/.]\s?(\d{1,2})\s?[-/.]\s?(\d{4}|\d{2})(?!\d)/.exec(t))) [mo, d, y] = order === 'mdy' ? [+m[1], +m[2], +m[3]] : [+m[2], +m[1], +m[3]];
    else {
      m = /([A-Z]{3})[A-Z]*\.?\s?(\d{1,2}),?\s?(\d{4})/.exec(t);
      const n = /(\d{1,2})[-\s]?([A-Z]{3})[A-Z]*\.?,?[-\s]?(\d{4}|\d{2})(?!\d)/.exec(t);
      if (m && MONTHS.includes(m[1])) [mo, d, y] = [MONTHS.indexOf(m[1]) + 1, +m[2], +m[3]];
      else if (n && MONTHS.includes(n[2])) [mo, d, y] = [MONTHS.indexOf(n[2]) + 1, +n[1], +n[3]];
      else return null;
    }
    if (y < 100) y += 2000;
    if (!(mo >= 1 && mo <= 12 && d >= 1 && d <= 31 && y >= 1990 && y <= 2100)) return null;
    return `${String(y).padStart(4, '0')}-${String(mo).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
  }

  function address(lines) {
    const items = [];
    for (const x of lines) for (const y of ((x.match(/,/g) || []).length >= 2 ? x.split(',') : [x])) if (strip(y, ' ,.')) items.push(strip(y, ' ,.'));
    for (let i = items.length - 1; i > 0; i--) if (/^[A-Z]{2}\.?\s*\d{5}(-\d{4})?$/.test(items[i])) items.splice(i - 1, 2, `${items[i - 1]}, ${items[i]}`);
    const city = /^([A-Za-z .'\-]+?)[,.]?\s*\b([A-Z]{2})[.,]?\s*(\d{5})(?:-\d{4})?$/;
    let end = -1;
    for (let i = items.length - 1; i > 0; i--) if (city.test(items[i])) { end = i; break; }
    if (end < 0) return null;
    const m = city.exec(items[end]), rest = items.slice(0, end);
    const out = Object.fromEntries(ADDRESS.map((p) => [p, null]));
    Object.assign(out, { city: m[1], state: m[2], postal_code: m[3] });
    const street = rest.findIndex((x) => /^(?:\d+\s?[A-Z]|P\.?\s?O\.?\s+Box|RR\s?\d)/i.test(x));
    if (street < 0 || street > 2 || rest.length - street > 2) return null;
    if (street) out.name = rest.slice(0, street).join(' ');
    out.line1 = rest[street];
    if (rest.length > street + 1) out.line2 = rest[street + 1];
    return out;
  }

  const shape = (s) => s.toUpperCase().replace(/\d/g, '#');
  const like = (form) => new RegExp((form[0] === '#' ? '(?<![0-9])' : '') + [...form].map((c) => (c === '#' ? '\\d' : c.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))).join('') + '(?![0-9])');
  const HAZMAT = /\b((?:UN|NA)\s?\d{4})\b[^,]*,(?:[^,]*,)?\s*(\d(?:\.\d)?)\s*,?\s*(?:PG\s*(I{1,3}))?/i;

  function convert(how, raw, spec, swaps) {
    const kind = how[0], text = one(raw);
    if (!text) return null;
    if (norm(text) in swaps) return swaps[norm(text)];
    if (kind === 'num' || kind === 'packs') {
      const found = nums(kind === 'num' ? text : [...text.matchAll(/\(([^()]*)\)/g)].map((m) => m[1]).join(' '));
      const v = found[how[1] >= 0 ? how[1] : found.length + how[1]];
      return v === undefined || (spec.type === 'integer' && !Number.isInteger(v)) ? null : v;
    }
    if (kind === 'date') return day(text, how[1]);
    if (kind === 'enum') {
      const words = text.split(' ').map((x) => norm(x.replace(/\d/g, ''))).map((w) => (w in swaps ? swaps[w] : w)), t = norm(text).replaceAll('3RD', 'THIRD');
      const hit = spec.options.find((v) => words.includes(v) || t.includes(norm(v)));
      return hit === undefined ? null : hit;
    }
    if (kind === 'mark') return text.split(' ').some(marked) || null;
    if (kind === 'digits') return (text.match(/\d+/g) || [])[how[1]] ?? null;
    let m;
    if (kind === 'like') return (m = like(how[1]).exec(text.toUpperCase())) ? m[0] : null;
    if (kind === 'hazmat') return (m = HAZMAT.exec(text)) ? m[how[1]] || null : null;
    const bare = (s) => s.replace(/\s*\([^()]*\)/g, '').trim();
    if (kind === 'hazname') return (m = /\b(?:UN|NA)\s?\d{4}\s*,\s*([^,]+),/i.exec(text)) ? m[1].trim() : bare(text) || null;
    if (kind === 'paren') return (m = /\(([^()]+)\)/.exec(text)) ? m[1] : null;
    let out = strip(text, ' :;.,*|_$');
    if (kind === 'noparen') out = bare(out);
    else if (kind === 'first') out = out.split(' ')[0];
    else if (kind === 'last') out = out.split(' ').at(-1);
    else if (kind === 'rest') out = out.split(' ').slice(1).join(' ');
    return norm(out) ? out : null;
  }

  const value = (how, text, spec, swaps) => (how[0] === 'address' ? address(text.split('\n')) : convert(how, text, spec, swaps));

  function ways(spec, v) {
    const t = spec.type;
    if (t === 'number' || t === 'integer') return [['num', 0], ['num', 1], ['num', 2], ['num', -1], ['packs', 0]];
    if (t === 'date') return [['date', 'mdy'], ['date', 'dmy']];
    if (t === 'enum' || t === 'boolean' || t === 'address') return [[{ enum: 'enum', boolean: 'mark', address: 'address' }[t]]];
    const out = [['text'], ['hazmat', 1], ['hazmat', 2], ['hazmat', 3], ['digits', 0], ['digits', 1], ['hazname'], ['noparen'], ['paren'], ['first'], ['last'], ['rest']];
    if (v && (String(v).match(/\d/g) || []).length >= 5 && String(v).split(' ').length < 3) out.unshift(['like', shape(String(v))]);
    return out;
  }

  const fits = (spec, text, v, swaps) => ways(spec, v).filter((how) => same(spec.type, value(how, text, spec, swaps), v));

  // ---- places on the page

  function tail(raw, n) {
    for (let i = 0; i < raw.length; i++) {
      if (n === 0) return raw.slice(i).replace(/^[ :;.#]+/, '');
      if (norm(raw[i])) n--;
    }
    return '';
  }

  function labelAt(row, label) {
    const out = [];
    for (let i = 0; i < row.length; i++) {
      let got = '';
      for (let j = i; j < row.length; j++) {
        const before = got.length;
        got += norm(row[j][0]);
        if (got.startsWith(label)) { out.push([i, j, got.length > label.length ? tail(row[j][0], label.length - before) : '']); break; }
        if (!label.startsWith(got)) break;
      }
    }
    return out;
  }

  function findLabel(rows, label, at) {
    let best = 1e9, where = null;
    rows.forEach((row, r) => {
      for (const [i, j, t] of labelAt(row, label)) {
        const dx = Math.abs(row[i][1] - at[0]), dy = Math.abs(mid(row[i]) - at[1]);
        if (dx <= 45 && 2 * dx + dy < best) { best = 2 * dx + dy; where = [r, i, j, t]; }
      }
    });
    return where;
  }

  const join = (rows) => [rows.filter((r) => r.length).map((r) => r.map((w) => w[0]).join(' ')).join('\n'), rows.flat()];
  const byX = (a, b) => a[1] - b[1];

  function until(words, fixed) {
    const k = words.findIndex((w, i) => i && (fixed.has(norm(w[0])) || marked(w[0]) || '□☐'.includes(w[0])));
    return k < 0 ? words : words.slice(0, k);
  }

  function take(place, rows, fixed) {
    let dx = 0, dy = 0;
    if (place.label) {
      const hit = findLabel(rows, place.label, place.at);
      if (!hit) {
        if (place.kind === 'row') return join([until(rows.flat().filter((w) => Math.abs(mid(w) - place.at[1]) <= 6 && place.x0 - 4 <= w[1] && w[1] < place.x1).sort(byX), fixed)]);
      } else {
        const [r, i, j, t] = hit;
        dx = rows[r][i][1] - place.at[0]; dy = mid(rows[r][i]) - place.at[1];
        if (place.kind === 'row') {
          const x0 = place.x0 + dx, x1 = place.x1 + dx;
          if (place.x0 === place.end) {
            let words = until(rows[r].slice(j + 1).filter((w) => w[1] < x1), fixed);
            if (words.length && !t && words[0][1] - rows[r][j][3] > 170) words = [];
            return [(t + ' ' + words.map((w) => w[0]).join(' ')).trim(), [...(t ? [rows[r][j]] : []), ...words]];
          }
          return join([until(rows[r].filter((w, k) => !(i <= k && k <= j) && x0 - 4 <= w[1] && w[1] < x1), fixed)]);
        }
      }
    }
    const [x0, y0, x1, y1] = [place.box[0] + dx, place.box[1] + dy, place.box[2] + dx, place.box[3] + dy], skip = place.skip || [];
    return join(rows.map((row) => row.filter((w) => x0 - 4 <= w[1] && w[1] < x1 && y0 <= mid(w) && mid(w) < y1 && !skip.includes(norm(w[0])))));
  }

  function ticked(place, rows) {
    for (const [v, label, x, y] of place.options) {
      for (const row of rows) {
        for (let k = 0; k < row.length; k++) {
          const w = row[k], near = Math.abs(mid(w) - y) <= 14 && Math.abs(w[1] - x) <= 30, n = norm(w[0]);
          if (near && (n === 'X' + label || n === 'V' + label)) return [v, [w]];
          if (near && n.startsWith(label.slice(0, n.length)) && n.length >= Math.min(3, label.length) && k && marked(row[k - 1][0]) && w[1] - row[k - 1][3] < 14) return [v, [row[k - 1], w]];
        }
      }
    }
    return ['', []];
  }

  // ---- the table

  function tableRows(table, rows) {
    const head = findLabel(rows, table.label, table.at), dy = head ? mid(rows[head[0]][head[1]]) - table.at[1] : 0;
    const top = table.y0 + dy;
    let bottom = 1e9;
    for (const row of rows) for (const [label, x] of table.ends) for (const [i] of labelAt(row, label)) if (mid(row[i]) > top + 4 && Math.abs(row[i][1] - x) < 45) bottom = Math.min(bottom, mid(row[i]) - 5);
    if (bottom > 1e8) bottom = table.y1 + dy;
    const words = rows.flat().filter((w) => top <= mid(w) && mid(w) < bottom);
    const starts = words.filter((w) => table.key[0] <= w[1] && w[1] < table.key[1] && nums(w[0]).length).map(mid).sort((a, b) => a - b);
    const firsts = starts.filter((y, i) => i === 0 || y - starts[i - 1] > 5), out = firsts.map(() => []);
    for (const w of words) {
      const i = firsts.findLastIndex((y) => mid(w) >= y - 4.5);
      if (i >= 0) out[i].push(w);
    }
    return out;
  }

  function cell(words, x0, x1) {
    const lines = [];
    for (const w of words.filter((w) => x0 <= w[1] && w[1] < x1).sort((a, b) => mid(a) - mid(b))) {
      if (lines.length && mid(w) - mid(lines.at(-1)[0]) <= 5) lines.at(-1).push(w); else lines.push([w]);
    }
    return join(lines.map((ln) => ln.sort(byX)));
  }

  // ---- reading

  const swapsFor = (field, own, shared) => Object.fromEntries([...shared, ...own].filter((t) => t.kind === 'means' && t.field === field).map((t) => [norm(t.text), t.value]));
  const plainText = (s) => s.toUpperCase().replace(/[^A-Z0-9]+/g, ' ').trim();

  function finish(name, spec, got, taught, page) {
    outer: for (const kind of ['says', 'blank']) {
      for (const [layer, t] of taught) {
        if (t.field !== name || t.kind !== kind) continue;
        if ((kind === 'says' && page.includes(plainText(t.text))) || (kind === 'blank' && empty(got.value) && !got.problem)) {
          got = { ...got, value: t.value, by: layer, rule: t.id };
          delete got.problem;
          break outer;
        }
      }
    }
    if (spec.type === 'boolean' && got.value === null) got.value = false;
    return got;
  }

  function valueOf(name, spec, [text, words], how, own, shared) {
    const v = value(how, text, spec, swapsFor(name, own, shared)), out = { value: v, text, words };
    if (v === null && norm(text)) out.problem = `cannot read “${one(text).slice(0, 40)}”`;
    return out;
  }

  const nothing = () => ({ value: null, text: '', words: [] });

  function read(specs, rules, shared, rows) {
    const own = rules.taught || [], fixed = new Set(rules.fixed || []);
    const taught = [...own.map((t) => ['layout', t]), ...shared.map((t) => ['all', t])];
    const page = ' ' + rows.flat().map((w) => w[0]).join(' ').toUpperCase().replace(/[^A-Z0-9]+/g, ' ') + ' ';
    const header = {}, lines = [], table = rules.table;
    for (const [name, spec] of Object.entries(specs.header)) {
      const rule = rules.header[name];
      let got = nothing();
      if (rule && rule.place.kind === 'tick') {
        const [v, words] = ticked(rule.place, rows);
        got = { value: v === '' ? null : v, text: words.map((w) => w[0]).join(' '), words };
      } else if (rule) got = valueOf(name, spec, take(rule.place, rows, fixed), rule.how, own, shared);
      header[name] = finish(name, spec, got, taught, page);
    }
    for (const words of table ? tableRows(table, rows) : []) {
      const line = {};
      for (const [name, spec] of Object.entries(specs.line)) {
        const c = table.fields[name];
        line[name] = finish(name, spec, c ? valueOf(name, spec, cell(words, c.x0, c.x1), c.how, own, shared) : nothing(), taught, '');
      }
      lines.push(line);
    }
    return { header, lines };
  }

  /* Printed text that is neither part of the form nor read by a rule: a note nobody has a rule for yet. */
  function leftover(rules, labels, rows, reading) {
    const at = (w) => `${w[1]}|${w[2]}`, used = new Set([...Object.values(reading.header), ...reading.lines.flatMap((l) => Object.values(l))].flatMap((f) => f.words.map(at)));
    const known = new Set(labels.map((l) => l[0])), out = [];
    for (const row of rows) {
      let run = [];
      for (const w of [...row, null]) {
        const n = w && norm(w[0]), free = w && !used.has(at(w)) && n.length >= 2 && !known.has(n) && !known.has(n.replace(/\d/g, ''));
        if (free && (!run.length || w[1] - run.at(-1)[3] < 14)) { run.push(w); continue; }
        if (run.length) out.push(run);
        run = free ? [w] : [];
      }
    }
    return out;
  }

  // ---- from a known value to a rule

  const isLabel = (w, labels) => labels.some(([t, x, y]) => t === norm(w[0]) && Math.abs(w[1] - x) < 14 && Math.abs(mid(w) - y) < 14);

  function labelRun(row, i, labels) {
    const out = [];
    while (i < row.length && isLabel(row[i], labels) && out.length < 6 && !(out.length && Math.abs(row[i][1] - row[out.at(-1)][3]) > 9)) out.push(i++);
    return out;
  }

  const anchor = (row, ks) => ({ label: ks.map((k) => norm(row[k][0])).join(''), shown: strip(ks.map((k) => row[k][0]).join(' '), ' :'), at: [row[ks[0]][1], Math.round(mid(row[ks[0]]) * 100) / 100] });

  function placeFor(rows, words, labels, spec) {
    const x0 = Math.min(...words.map((w) => w[1])), y0 = Math.min(...words.map(mid)), x1 = Math.max(...words.map((w) => w[3])), y1 = Math.max(...words.map(mid));
    const keys = new Set(words.map((w) => `${w[1]}|${w[2]}`)), has = (w) => keys.has(`${w[1]}|${w[2]}`);
    labels = labels.filter((q) => !words.some((w) => q[0] === norm(w[0]) && Math.abs(w[1] - q[1]) < 14 && Math.abs(mid(w) - q[2]) < 14));
    const r = rows.findIndex((row) => row.some(has)), row = rows[r], mine = row.map((w, k) => (has(w) ? k : -1)).filter((k) => k >= 0);
    const right = mine.at(-1) + 1 < row.length ? row[mine.at(-1) + 1][1] : 612;
    if (y1 - y0 < 6 && spec.type !== 'address') {
      const runs = [];
      for (let k = 0; k < row.length;) {
        const run = mine.includes(k) ? [] : labelRun(row, k, labels);
        if (run.length && norm(run.map((q) => row[q][0]).join('')).length >= 2) runs.push(run);
        k = run.length ? run.at(-1) + 1 : k + 1;
      }
      const left = runs.filter((q) => q.at(-1) < mine[0]).at(-1);
      if (left && row[mine[0]][1] - row[left.at(-1)][3] < 160 && left.at(-1) === mine[0] - 1) {
        const end = row[left.at(-1)][3];
        return { kind: 'row', ...anchor(row, left), end, x0: end, x1: right === 612 ? 612 : Math.max(x1 + 2, right - (right - x1 > 24 ? 16 : 3)) };
      }
      const long = runs.filter((q) => norm(q.map((z) => row[z][0]).join('')).length >= 5).sort((a, b) => Math.abs(row[a[0]][1] - x0) - Math.abs(row[b[0]][1] - x0));
      if (long.length) return { kind: 'row', ...anchor(row, long[0]), end: row[long[0].at(-1)][3], x0: x0 - 14, x1: Math.min(right, x1 + 30) - 2 };
    }
    let best = null;
    for (let q = r - 1; q >= 0 && !best; q--) {
      const up = rows[q];
      if (y0 - mid(up[0]) > 60) break;
      for (let k = 0; k < up.length; k++) {
        if (!isLabel(up[k], labels) || (k && isLabel(up[k - 1], labels) && up[k][1] - up[k - 1][3] <= 9)) continue;
        const run = labelRun(up, k, labels);
        if ((up[run[0]][1] < x1 + 6 && up[run.at(-1)][3] > x0 - 6) || (spec.type === 'address' && up[run[0]][1] - x0 >= 0 && up[run[0]][1] - x0 < 130 && mid(up[0]) < y0)) { best = [up, run]; break; }
      }
    }
    const all = rows.flat();
    const beside = all.filter((w) => y0 - 4 <= mid(w) && mid(w) <= y1 + 4 && w[1] > x1 + 5 && !has(w)).map((w) => w[1]);
    const edge = Math.max(x1 + 2, (beside.length ? Math.min(...beside) : 616) - (beside.length ? 12 : 4));
    const below = all.filter((w) => mid(w) > y1 + 5 && isLabel(w, labels) && w[1] < edge && w[3] > x0 - 4).map((w) => mid(w) - Math.max(5, Math.min(10, 0.35 * (mid(w) - y1))));
    const most = y1 + (spec.type === 'string' ? 40 : spec.type === 'address' ? 14 : 9);
    const box = [x0 - 2, y0 - 6, edge, Math.min(...below, most)];
    const inside = [...new Set(all.filter((w) => box[0] - 4 <= w[1] && w[1] < box[2] && box[1] <= mid(w) && mid(w) < box[3] && isLabel(w, labels) && !has(w)).map((w) => norm(w[0])))].sort();
    return { ...(best ? { kind: 'below', ...anchor(...best) } : { kind: 'box' }), box, ...(inside.length ? { skip: inside } : {}) };
  }

  /* Of several ways that give the same value, the first that finds something on most other pages of the group. */
  function widest(found, texts, spec, swaps) {
    let best = -1, how = found[0];
    for (const h of found) {
      const n = texts.filter((t) => !empty(value(h, t, spec, swaps))).length / (texts.length || 1);
      if (n > best + 0.25) { best = n; how = h; }
    }
    return how;
  }

  /* The rule that reads this value from these words, or null when no way of reading gives it. */
  function ruleFrom(spec, rows, words, v, labels, swaps, fixed, others) {
    const place = placeFor(rows, words, labels, spec), found = fits(spec, take(place, rows, fixed)[0], v, swaps);
    return found.length ? { place, how: widest(found, others.map((o) => take(place, o, fixed)[0]), spec, swaps) } : null;
  }

  /* The same for a value in the table: the column these words stand in. */
  function columnFrom(spec, table, rows, words, v, swaps, others) {
    const range = table && table.cols.find(([a, b]) => a <= words[0][1] && words[0][1] < b);
    const row = range && tableRows(table, rows).find((r) => r.some((w) => w[1] === words[0][1] && w[2] === words[0][2]));
    if (!row) return null;
    const found = fits(spec, cell(row, ...range)[0], v, swaps), texts = others.flatMap((o) => tableRows(table, o).map((r) => cell(r, ...range)[0]));
    return found.length ? { x0: range[0], x1: range[1], how: widest(found, texts, spec, swaps) } : null;
  }

  // ---- trying a change

  const plain = (reading) => { const f = (o) => Object.fromEntries(Object.entries(o).map(([k, v]) => [k, v.value])); return { header: f(reading.header), lines: reading.lines.map(f) }; };

  function compare(specs, got, known) {
    const out = {};
    const put = (key, spec, a, b) => { if (!(empty(a) && empty(b))) out[key] = same(spec.type, a, b); };
    for (const [name, spec] of Object.entries(specs.header)) put(`header.${name}`, spec, got.header[name], known.header[name]);
    for (let i = 0; i < Math.max(got.lines.length, known.lines.length); i++) for (const [name, spec] of Object.entries(specs.line)) put(`lines.${i}.${name}`, spec, (got.lines[i] || {})[name], (known.lines[i] || {})[name]);
    return out;
  }

  return { norm, empty, same, mid, read, leftover, ruleFrom, columnFrom, swapsFor, address, day, nums, plain, compare, plainText, placeFor, take, tableRows, value };
})();
if (typeof module !== 'undefined') module.exports = Zones;
