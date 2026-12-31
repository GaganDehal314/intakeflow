// IntakeFlow review screen. Plain JavaScript, no build step.
// Everything that comes from a document or a person is set as text, never as HTML.
'use strict';

// ------------------------------------------------------------------ helpers

function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'class') el.className = v;
    else if (k === 'value') el.value = v;
    else if (k === 'checked') el.checked = true;
    else el.setAttribute(k, v === true ? '' : k === 'href' || k === 'src' ? Side.at(v) : v);
  }
  for (const c of kids.flat(3)) if (c !== null && c !== undefined && c !== false) el.append(c);
  return el;
}
function s(tag, props, ...kids) {
  const el = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v); else el.setAttribute(k, v);
  }
  el.append(...kids);
  return el;
}
/** Replace what is inside an element; false, null and undefined are skipped. */
function fill(el, ...kids) { el.replaceChildren(...kids.flat(3).filter((k) => k !== null && k !== undefined && k !== false)); }
const $app = document.getElementById('app');
let me = null;

class ApiError extends Error { constructor(status, message) { super(message); this.status = status; } }

async function api(path, opts = {}) {
  const o = { method: opts.method || (opts.json || opts.form ? 'POST' : 'GET'), headers: { 'X-Requested-With': 'intakeflow' } };
  if (opts.json) { o.headers['Content-Type'] = 'application/json'; o.body = JSON.stringify(opts.json); }
  if (opts.form) o.body = opts.form;
  let r;
  try { r = await fetch(Side.at(path), o); } catch (e) { throw new ApiError(0, 'The server cannot be reached. Check your connection.'); }
  const body = (r.headers.get('content-type') || '').includes('json') ? await r.json() : null;
  if (!r.ok) {
    const d = body && body.detail;
    const text = Array.isArray(d) ? d.map((x) => x.msg).join('; ') : d;
    if (r.status === 401 && me) { me = null; start(); }
    throw new ApiError(r.status, text || `The server answered ${r.status}`);
  }
  return body;
}

function toast(text, bad) {
  const t = h('div', { class: 'toast' + (bad ? ' err' : '') }, text);
  document.getElementById('toasts').append(t);
  setTimeout(() => t.remove(), bad ? 8000 : 4000);
}
/** Run an action with its button disabled, and show what went wrong. */
async function busy(btn, fn) {
  if (btn) btn.disabled = true;
  try { return await fn(); } catch (e) { toast(e.message, true); return undefined; } finally { if (btn) btn.disabled = false; }
}

const UPPER = new Set(['po', 'id', 'uom', 'bl', 'pro', 'bol', 'hts', 'gl', 'so', 'cbm', 'lb', 'upc', 'sku']);
function human(name) {
  const words = String(name || '').replace(/\./g, ' ').split('_').join(' ').split(' ').filter(Boolean);
  return words.map((w, i) => (UPPER.has(w.toLowerCase()) ? w.toUpperCase() : i === 0 ? w[0].toUpperCase() + w.slice(1) : w)).join(' ');
}
const STATUS = { needs_review: 'Needs review', exported: 'Exported', failed: 'Failed', delivery_failed: 'Not delivered', rejected: 'Rejected', ignored: 'Ignored', processing: 'Reading', received: 'Waiting' };
const chip = (st) => h('span', { class: `chip ${st}` }, STATUS[st] || st);
function when(iso) {
  const d = new Date(iso), o = { timeZone: me.timezone };
  const same = d.toLocaleDateString('en-CA', o) === new Date().toLocaleDateString('en-CA', o);
  return d.toLocaleString(undefined, same ? { ...o, hour: 'numeric', minute: '2-digit' } : { ...o, month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
}
const can = (role) => ['viewer', 'reviewer', 'admin'].indexOf(me.role) >= ['viewer', 'reviewer', 'admin'].indexOf(role);
const plural = (n, one, many) => `${n} ${n === 1 ? one : many || one + 's'}`;

function dialog(title, body, buttons) {
  const d = h('dialog', { 'aria-label': title },
    h('div', { class: 'dh' }, h('h2', {}, title), h('button', { class: 'plain', 'aria-label': 'Close', onclick: () => d.close() }, 'Close')),
    h('div', { class: 'db' }, body), buttons && h('div', { class: 'df' }, buttons));
  d.addEventListener('close', () => d.remove());
  document.body.append(d);
  d.showModal();
  return d;
}

// ------------------------------------------------------------------ routing

let leaving = null; // the open page's clean-up; returns false to stay
let timers = [];
const every = (ms, fn) => timers.push(setInterval(() => { if (!document.hidden) fn(); }, ms));

function go(path) { history.pushState(null, '', Side.at(path)); render(); }
document.addEventListener('click', (e) => {
  const a = e.target.closest('a[href^="/"]');
  if (!a || a.target || e.metaKey || e.ctrlKey || e.shiftKey || a.pathname.startsWith(Side.at('/api/')) || a.pathname.startsWith('/auth/')) return;
  e.preventDefault();
  if (leaving && leaving() === false) return;
  go(a.getAttribute('href'));
});
window.addEventListener('popstate', () => render());

async function start() {
  const ses = await api('/api/session').catch((e) => ({ problem: e.message }));
  if (ses.problem) { fill($app, h('p', { class: 'loading' }, ses.problem)); return; }
  if (!ses.signed_in) { Side.draw(null); signIn(ses); return; }
  me = ses;
  render();
}

function render() {
  timers.forEach(clearInterval); timers = []; leaving = null;
  document.querySelectorAll('dialog').forEach((d) => d.remove());
  const path = Side.path();
  const page = path.startsWith('/jobs/') ? review : path === '/add' ? add : path === '/instructions' ? instructions : path === '/dashboard' ? dashboard : path === '/learned' ? learned : path === '/settings' ? settings : documents;
  const link = (href, label, on) => h('a', { href, class: on ? 'on' : '', 'aria-current': on ? 'page' : null }, label);
  const main = h('main', { class: page === review ? 'wide' : '' }, h('p', { class: 'loading' }, 'Loading…'));
  fill($app, 
    h('header', { class: 'top' },
      h('a', { class: 'brand', href: '/' }, h('img', { src: '/ui/icon.svg', alt: '' }), h('span', {}, 'IntakeFlow')),
      h('nav', { 'aria-label': 'Main' }, can('reviewer') && link('/add', 'Add documents', page === add), link('/instructions', 'Instructions', page === instructions),
        link('/', 'Approve', page === documents || page === review), h('a', { href: '/layouts', target: '_self' }, 'Layouts'), link('/dashboard', 'Dashboard', page === dashboard),
        me.matching && link('/learned', 'Learned matches', page === learned), link('/settings', 'Settings', page === settings)),
      h('div', { class: 'who' }, h('span', {}, me.tenant), me.kind === 'user' && h('span', {}, me.user),
        me.kind === 'user' && h('button', { class: 'small', onclick: (e) => busy(e.target, async () => { await api('/api/logout', { method: 'POST' }); me = null; history.replaceState(null, '', Side.at('/')); start(); }) }, 'Sign out'))),
    main);
  document.title = Side.base ? `${me.tenant} · IntakeFlow` : 'IntakeFlow';
  sidebar();
  Promise.resolve(page(main)).catch((e) => fill(main, h('div', { class: 'empty' }, h('b', {}, 'This page could not be shown'), e.message)));
}

/** The tabs with what waits in each. A new tab is made here, from a template. */
function sidebar() {
  const show = () => Side.draw(me.tabs, can('admin') && newTab);
  show();
  every(20000, () => api('/api/tabs').then((r) => { if (JSON.stringify(r.tabs) !== JSON.stringify(me.tabs)) { me.tabs = r.tabs; show(); } }, () => {}));
}
async function newTab() {
  const d = await busy(null, () => api('/api/tabs'));
  if (!d) return;
  const name = h('input', { required: true, maxlength: 60, placeholder: 'Name of the client' });
  const kind = h('select', {}, d.templates.map((t) => h('option', { value: t.id }, t.name)));
  const btn = h('button', { class: 'primary' }, 'Add tab');
  const form = h('form', { id: 'newtab', onsubmit: (e) => { e.preventDefault(); busy(btn, async () => { const r = await api('/api/tabs', { json: { name: name.value, template: kind.value } }); location.assign(`/tab/${r.id}/`); }); } },
    h('label', { class: 'field' }, 'Name', name), h('label', { class: 'field' }, 'Documents', kind),
    h('p', { class: 'mut' }, 'A tab has its own documents, instructions, layouts and dashboard. Nothing in it is seen in another tab.'));
  btn.setAttribute('form', 'newtab');
  dialog('Add a tab', form, [btn]);
  name.focus();
}

// ------------------------------------------------------------------ signing in

function signIn(ses) {
  const problem = new URLSearchParams(location.search).get('problem');
  const field = (label, props) => h('label', { class: 'field' }, label, h('input', props));
  const err = h('div', { class: 'note err', role: 'alert', hidden: !problem }, problem || '');
  const send = async (e, path) => {
    e.preventDefault();
    const btn = e.target.querySelector('button');
    btn.disabled = true;
    try {
      await api(path, { json: Object.fromEntries(new FormData(e.target)) });
      if (problem) history.replaceState(null, '', '/');
      start();
    } catch (x) { err.textContent = x.message; err.hidden = false; btn.disabled = false; }
  };
  const kids = ses.setup_needed
    ? [h('h1', {}, 'Create the first administrator'), h('p', { class: 'mut' }, 'The setup code is printed in the server log.'), err,
      h('form', { onsubmit: (e) => send(e, '/api/setup') }, field('Setup code', { name: 'code', required: true, autocomplete: 'off' }),
        field('Your name', { name: 'name', autocomplete: 'name' }), field('Email', { name: 'email', type: 'email', required: true, autocomplete: 'username' }),
        field('Password (at least 12 characters)', { name: 'password', type: 'password', required: true, minlength: 12, autocomplete: 'new-password' }),
        h('button', { class: 'primary' }, 'Create account'))]
    : [h('h1', {}, 'Sign in to IntakeFlow'), err,
      ses.sso && h('a', { class: 'btn', href: '/auth/sso' }, ses.sso), ses.sso && ses.password_login && h('p', { class: 'or' }, 'or'),
      ses.password_login && h('form', { onsubmit: (e) => send(e, '/api/login') }, field('Email', { name: 'email', type: 'email', required: true, autocomplete: 'username' }),
        field('Password', { name: 'password', type: 'password', required: true, autocomplete: 'current-password' }), h('button', { class: 'primary' }, 'Sign in'))];
  fill($app, h('main', { class: 'card signin' }, kids));
}

/** What is being read right now, and whether the day's limit has stopped it. */
function inProgress(d) {
  const b = d.budget;
  return [b.reached && h('div', { class: 'note err' }, `Today's limit for model costs is reached ($${b.spent_usd.toFixed(2)} of $${b.limit_usd.toFixed(2)}). ${d.processing.length ? 'Waiting documents are' : 'New documents will be'} read after midnight, or once the limit is raised.`),
    d.processing.map((k) => h('div', { class: 'note' }, k.status !== 'queued' && h('span', { class: 'spin' }), ` ${k.status === 'queued' ? 'Waiting' : k.again ? 'Reading again' : 'Reading'}: ${k.files.join(', ')}`))];
}

// ------------------------------------------------------------------ adding documents

const FILES = '.pdf,.tif,.tiff,.png,.jpg,.jpeg,.xlsx,.docx,.csv';
let sentHere = []; // uploads of this visit: {id, files}

async function add(main) {
  if (!can('reviewer')) { go('/'); return; }
  const picker = h('input', { type: 'file', multiple: true, hidden: true, accept: FILES, 'aria-label': 'Files', onchange: () => { send([...picker.files]); picker.value = ''; } });
  const together = h('input', { type: 'checkbox' });
  const pick = h('button', { class: 'primary', onclick: () => picker.click() }, 'Choose files');
  const zone = h('div', { class: 'card dropzone' }, h('b', {}, 'Drop your documents here'), h('p', { class: 'mut' }, 'PDF, scans and photos (TIFF, PNG, JPG), Excel, Word or CSV. Up to 32 MB each.'), pick, picker,
    h('label', { class: 'check' }, together, h('span', {}, 'These files belong together, check them against each other')));
  const state = h('div', {}), list = h('div', {});
  fill(main, h('div', { class: 'head' }, h('div', {}, h('h1', {}, 'Add documents'), h('p', { class: 'mut' }, ['They are read with your ', h('a', { href: '/instructions' }, 'instructions'), ' as they are now, then wait for you under ', h('a', { href: '/' }, 'Approve'), '.']))), zone, state, list);

  async function send(files) {
    if (!files.length) return;
    const sets = together.checked ? [files] : files.map((f) => [f]);
    pick.disabled = true;
    for (const [i, set] of sets.entries()) {
      pick.textContent = sets.length > 1 ? `Sending ${i + 1} of ${sets.length}` : 'Sending';
      const form = new FormData();
      set.forEach((f) => form.append('files', f));
      try { const r = await api('/api/upload', { form }); sentHere.unshift({ id: r.upload_id, files: set.map((f) => f.name) }); } catch (e) { toast(set.length === 1 && !e.message.includes(set[0].name) ? `${set[0].name}: ${e.message}` : e.message, true); }
    }
    pick.disabled = false; pick.textContent = 'Choose files';
    load();
  }
  main.ondragover = (e) => { if ([...e.dataTransfer.types].includes('Files')) { e.preventDefault(); zone.classList.add('over'); } };
  main.ondragleave = (e) => { if (!main.contains(e.relatedTarget)) zone.classList.remove('over'); };
  main.ondrop = (e) => { e.preventDefault(); zone.classList.remove('over'); send([...e.dataTransfer.files]); };

  let last = '';
  async function load() {
    const [d, ...mine] = await Promise.all([api('/api/jobs?limit=12'), ...sentHere.slice(0, 30).map((u) => (u.done ? u.done : api(`/api/uploads/${u.id}`).then((r) => { if (['done', 'failed'].includes(r.status)) u.done = r; return r; })))]);
    const sig = JSON.stringify([d, mine]);
    if (sig === last) return;
    last = sig;
    fill(state, d.budget.reached && inProgress({ ...d, processing: [] }));
    const shown = new Set(mine.flatMap((m) => m.documents.map((j) => j.id)));
    const row = (j) => h('tr', { onclick: (e) => { if (!e.target.closest('a')) go(`/jobs/${j.id}`); } }, h('td', {}, h('a', { href: `/jobs/${j.id}` }, j.attachment || j.id), h('div', { class: 'sub' }, [j.document_type && human(j.document_type), j.number, j.part && `part ${j.part.number} of ${j.part.of}`].filter(Boolean).join(' · '))),
      h('td', {}, chip(j.status)), h('td', {}, h('div', { class: 'sub', title: j.error || j.first_flag || '' }, j.error || j.first_flag || (j.status === 'needs_review' ? 'Ready to approve' : ''))));
    const waiting = (u, m) => h('tr', { class: 'still' }, h('td', {}, u.files.join(', ')), h('td', {}, m.status === 'failed' ? h('span', { class: 'chip failed' }, 'Not read') : m.status === 'queued' ? h('span', { class: 'chip' }, 'Waiting') : h('span', { class: 'chip' }, h('span', { class: 'spin' }), 'Reading')), h('td', { class: 'mut' }, m.error || (m.status === 'queued' ? '' : 'About half a minute per page or two')));
    const table = (title, rows) => rows.length > 0 && h('section', { class: 'sect' }, h('div', { class: 'sh' }, h('h2', {}, title)), h('div', { class: 'card tablewrap' }, h('table', { class: 'docs added' }, h('thead', {}, h('tr', {}, ['File', 'Status', 'What needs attention'].map((t) => h('th', {}, t)))), h('tbody', {}, rows))));
    fill(list, table('Just added', mine.flatMap((m, i) => (m.documents.length && m.status !== 'queued' ? m.documents.map(row) : [waiting(sentHere[i], m)]))),
      table('Earlier', d.items.filter((j) => !shown.has(j.id) && j.status !== 'processing').map(row)));
  }
  await load();
  every(2500, () => load().catch(() => {}));
}

// ------------------------------------------------------------------ instructions

const ABOUT = { 'company-context.md': 'Who the company is, who it deals with, what its documents mean.', 'field-rules.md': 'How single fields are read. A heading names the field.' };

async function instructions(main) {
  const d = await api('/api/instructions');
  const admin = can('admin');
  const files = [...d.files, ...(admin ? d.starters.map((s) => ({ ...s, version: 0, headings: [], fresh: true })) : [])];
  const order = (n) => (n === 'company-context.md' ? 0 : n === 'field-rules.md' ? 1 : 2);
  files.sort((a, b) => order(a.name) - order(b.name) || a.name.localeCompare(b.name));
  const q = new URLSearchParams(location.search), asked = q.get('file');
  let cur = files.find((f) => f.name === asked);
  if (!cur && asked && admin && asked.endsWith('.md')) { cur = { name: asked, version: 0, text: `# ${human(asked.slice(0, -3).replaceAll('-', '_'))}\n\n`, headings: [], fresh: true }; files.push(cur); }
  cur = cur || files[0];
  const head = h('div', { class: 'head' }, h('div', {}, h('h1', {}, 'Instructions'), h('p', { class: 'mut' }, 'Written by you, in plain words. Every document is read with the newest version of these files.')),
    admin && d.files.length < d.max_files && h('button', { onclick: newFile }, 'New file'));
  const stale = d.outdated > 0 && can('reviewer') && h('div', { class: 'note row' }, h('span', { class: 'growing' }, `${plural(d.outdated, 'waiting document')} ${d.outdated === 1 ? 'was' : 'were'} read before your last change.`),
    h('button', { class: 'small', onclick: (e) => busy(e.target, async () => { const r = await api('/api/instructions/apply', { method: 'POST' }); toast(`${plural(r.queued, 'document')} will be read again`); go('/'); }) }, d.outdated === 1 ? 'Read it again' : 'Read them again'));
  if (!cur) { fill(main, head, h('div', { class: 'card empty' }, h('b', {}, 'Nothing written yet'), 'An administrator can write instructions here.')); return; }

  let dirty = false;
  const text = h('textarea', { class: 'md', spellcheck: 'true', 'aria-label': cur.name, maxlength: d.max_chars, readonly: !admin, value: cur.text });
  const count = h('small', { class: 'growing' });
  const understood = h('div', {});
  const saveBtn = h('button', { class: 'primary', disabled: !cur.fresh, onclick: save }, cur.fresh ? 'Create file' : 'Save');
  function stateLine() { count.textContent = dirty ? 'Unsaved changes' : cur.fresh ? 'Not created yet' : `Version ${cur.version}, saved ${when(cur.at)} by ${cur.author}${cur.in_use ? '' : '. Nothing written yet, so it has no effect'}`; }
  function show(hs) {
    const of = (k) => hs.filter((x) => x.about === k);
    fill(understood, hs.length ? [
      of('field').length > 0 && [h('h3', {}, 'Rules for these fields'), h('div', { class: 'chips' }, of('field').map((x) => h('span', { class: 'chip ok', title: x.name }, x.heading)))],
      of('document_type').length > 0 && [h('h3', {}, 'For this kind of document'), h('div', { class: 'chips' }, of('document_type').map((x) => h('span', { class: 'chip ok' }, x.heading)))],
      of('general').length > 0 && [h('h3', {}, 'For the whole document'), h('div', { class: 'chips' }, of('general').map((x) => h('span', { class: 'chip' }, x.heading)))]]
      : h('p', { class: 'mut' }, cur.name === 'field-rules.md' ? 'No headings yet. Pick a field below to start a rule.' : 'Everything you write applies to the whole document.'));
  }
  let wait;
  text.addEventListener('input', () => {
    dirty = true; saveBtn.disabled = false; stateLine();
    clearTimeout(wait);
    wait = setTimeout(() => api('/api/instructions/check', { json: { text: text.value } }).then((r) => show(r.headings), () => {}), 400);
  });
  async function save() {
    const r = await busy(saveBtn, () => api(`/api/instructions/${cur.name}`, { method: 'PUT', json: { text: text.value, based_on: cur.version } }));
    if (!r) return;
    dirty = false;
    toast(r.changed ? `Saved as version ${r.version}. The next document is read with it.` : 'Nothing changed');
    go(`/instructions?file=${encodeURIComponent(r.name)}`);
  }
  function insert(name) {
    const at = text.value.replace(/\s+$/, '');
    text.value = `${at}\n\n## ${name}\n`;
    text.focus(); text.setSelectionRange(text.value.length, text.value.length); text.scrollTop = text.scrollHeight;
    text.dispatchEvent(new Event('input'));
  }
  function newFile() {
    const name = h('input', { required: true, placeholder: 'For example: shipping-rules', maxlength: 40 });
    const btn = h('button', { class: 'primary', onclick: () => { const n = name.value.trim().toLowerCase().replace(/\.md$/, '').replace(/[\s_]+/g, '-'); if (!/^[a-z0-9][a-z0-9-]*$/.test(n)) { name.setCustomValidity('Use letters, digits and dashes'); name.reportValidity(); name.setCustomValidity(''); return; } if (dirty && !window.confirm('Leave without saving your changes?')) return; dlg.close(); go(`/instructions?file=${n}.md`); } }, 'Start writing');
    const dlg = dialog('New file', [h('label', { class: 'field' }, 'Name', name), h('p', { class: 'mut' }, 'It is read together with the other files.')], [btn]);
    name.focus();
  }
  async function history() {
    const vs = await api(`/api/instructions/${cur.name}/versions`);
    const view = h('pre', { class: 'md' });
    let pick = vs[0];
    const restore = h('button', { class: 'primary', disabled: true, onclick: () => { dlg.close(); text.value = pick.text; text.dispatchEvent(new Event('input')); toast(`Version ${pick.version} is in the editor. Save to use it.`); } }, 'Put in the editor');
    const rows = vs.map((v) => h('button', { class: 'opt', onclick: (e) => { choose(v, e.currentTarget); } }, h('b', {}, `Version ${v.version}${v.deleted ? ', deleted' : ''}`), h('small', {}, [when(v.at), v.author, !v.deleted && v.note].filter(Boolean).join(' · '))));
    function choose(v, el) { pick = v; rows.forEach((r) => r.classList.remove('on')); el.classList.add('on'); view.textContent = v.text; restore.disabled = !admin || !!v.deleted || v.version === cur.version; }
    const dlg = dialog(`Earlier versions of ${cur.name}`, [h('div', { class: 'opts vers' }, rows), view], [restore]);
    choose(vs[0], rows[0]);
  }
  const remove = () => { const b = h('button', { class: 'primary', onclick: () => busy(b, async () => { await api(`/api/instructions/${cur.name}?based_on=${cur.version}`, { method: 'DELETE' }); dlg.close(); dirty = false; toast('Deleted'); go('/instructions'); }) }, 'Delete file'); const dlg = dialog(`Delete ${cur.name}?`, h('p', {}, 'Documents are no longer read with it. Start a file with the same name to get its earlier versions back.'), [b]); };

  fill(main, head, stale,
    h('div', { class: 'tabs files', role: 'group', 'aria-label': 'Files' }, files.map((f) => h('a', { class: `btn ${f === cur ? 'on' : ''}`, href: `/instructions?file=${encodeURIComponent(f.name)}`, 'aria-current': f === cur ? 'page' : null }, f.name, f.fresh && h('small', {}, 'not created')))),
    h('div', { class: 'editor' },
      h('section', { class: 'card pad' }, h('p', { class: 'mut' }, ABOUT[cur.name] || 'Read together with the other files.'), text,
        h('div', { class: 'row' }, count, cur.version > 0 && h('button', { class: 'plain', onclick: (e) => busy(e.target, history) }, 'Earlier versions'), cur.version > 0 && h('a', { class: 'btn plain', href: `/api/instructions/${cur.name}`, target: '_blank' }, 'Download'),
          admin && cur.version > 0 && h('button', { class: 'plain danger', onclick: remove }, 'Delete'), admin && saveBtn)),
      h('aside', { class: 'card pad' }, h('h2', {}, 'How it is understood'), understood,
        cur.name !== 'company-context.md' && [h('h2', {}, 'Fields'), h('p', { class: 'mut' }, admin ? 'Pick one to start a rule for it. A new field is added in the setup, not here.' : 'What is read from a document.'),
          h('div', { class: 'fieldlist' }, d.fields.map((f) => h('button', { class: 'opt', disabled: !admin, onclick: () => insert(f.name) }, h('b', {}, f.name), h('small', {}, [f.description, f.level === 'line' && 'on every line', me.document_types.length > 1 && f.document_types.length < me.document_types.length && `${human(f.document_types[0]).toLowerCase()} only`].filter(Boolean).join(' · ')))))])));
  show(cur.headings); stateLine();
  leaving = () => !dirty || window.confirm('Leave without saving your changes?');
  window.onbeforeunload = () => (dirty ? 'unsaved' : undefined);
  main.onkeydown = (e) => { if ((e.metaKey || e.ctrlKey) && e.key === 's' && admin) { e.preventDefault(); if (!saveBtn.disabled) save(); } };
}

// ------------------------------------------------------------------ documents

const VIEWS = [['open', 'To do', 'needs_review,delivery_failed,failed'], ['exported', 'Exported', 'exported'], ['rejected', 'Rejected', 'rejected'], ['ignored', 'Ignored', 'ignored'], ['all', 'All', '']];

async function documents(main) {
  const q = new URLSearchParams(location.search);
  const view = VIEWS.find((v) => v[0] === q.get('view')) || VIEWS[0];
  const type = q.get('type') || '', PAGE = 50;
  let search = q.get('q') || '', offset = 0, last = '', wasReading = 0;
  const url = (o) => { const p = new URLSearchParams({ view: view[0], q: search, type, ...o }); [...p].forEach(([k, v]) => { if (!v) p.delete(k); }); return '/?' + p; };

  const tabs = h('div', { class: 'tabs', role: 'group', 'aria-label': 'Status' });
  const box = h('input', { class: 'search', type: 'search', placeholder: 'Search number, customer, sender, file', 'aria-label': 'Search documents', value: search });
  let wait;
  box.addEventListener('input', () => { clearTimeout(wait); wait = setTimeout(() => { search = box.value.trim(); offset = 0; history.replaceState(null, '', Side.at(url({}))); load(true); }, 250); });
  const reading = h('div', {}), list = h('div', { class: 'card tablewrap' });
  fill(main, 
    h('div', { class: 'head' }, h('h1', {}, 'Approve'), h('div', { class: 'row' },
      can('reviewer') && me.inboxes > 0 && h('button', { onclick: (e) => busy(e.target, async () => { const r = await api('/api/poll', { method: 'POST' }); const bad = Object.entries(r.sources).filter(([, v]) => !v.ok); toast(bad.length ? `Could not check ${bad.map(([k, v]) => `${k}: ${v.error}`).join('; ')}` : r.documents.length ? `${plural(r.documents.length, 'new document')}` : 'No new documents', bad.length); load(true); }) }, 'Check inbox now'),
      can('reviewer') && h('a', { class: 'btn primary', href: '/add' }, 'Add documents'))),
    h('div', { class: 'head' }, tabs, h('div', { class: 'row' },
      me.document_types.length > 1 && h('select', { 'aria-label': 'Document type', onchange: (e) => go(url({ type: e.target.value })) },
        h('option', { value: '' }, 'All types'), me.document_types.map((t) => h('option', { value: t, selected: t === type }, human(t)))), box)),
    reading, list);

  async function load(force) {
    const d = await api('/api/jobs?' + new URLSearchParams({ status: view[2], search, document_type: type, limit: PAGE, offset }));
    const sig = JSON.stringify([d, offset]);
    if (!force && sig === last) return;
    last = sig;
    const n = (st) => (st ? st.split(',').reduce((a, x) => a + (d.counts[x] || 0), 0) : Object.values(d.counts).reduce((a, x) => a + x, 0));
    fill(tabs, ...VIEWS.map((v) => h('button', { class: v === view ? 'on' : '', 'aria-pressed': String(v === view), onclick: () => go(url({ view: v[0] })) }, `${v[1]} ${n(v[2])}`)));
    if (wasReading > d.processing.length) toast('Finished reading');
    wasReading = d.processing.length;
    fill(reading, inProgress(d));
    if (!d.items.length) {
      const any = search || type;
      fill(list, h('div', { class: 'empty' }, h('b', {}, any ? 'No documents match' : view[0] === 'open' ? 'Nothing to do' : 'No documents here'),
        any ? 'Try another search.' : view[0] === 'open' ? 'Documents show up here once they are read. Start with “Add documents”.' : ''));
      return;
    }
    fill(list, h('table', { class: 'docs' }, h('colgroup', {}, ['c-doc', 'c-from', 'c-status', 'c-what', 'c-when'].map((c) => h('col', { class: c }))),
      h('thead', {}, h('tr', {}, ['Document', 'From', 'Status', view[0] === 'exported' ? 'Record' : 'What needs attention', 'Received'].map((t) => h('th', {}, t)))),
      h('tbody', {}, d.items.map((j) => h('tr', { onclick: (e) => { if (!e.target.closest('a')) go(`/jobs/${j.id}`); } },
        h('td', {}, h('a', { href: `/jobs/${j.id}` }, j.number || j.attachment || j.id), h('div', { class: 'sub' }, [j.document_type && human(j.document_type), j.number && j.attachment, j.part && `part ${j.part.number} of ${j.part.of}`].filter(Boolean).join(' · '))),
        h('td', {}, j.party || j.sender || '', h('div', { class: 'sub' }, j.party ? j.sender : j.subject)),
        h('td', {}, chip(j.status), j.feedback && h('div', { class: 'sub' }, j.feedback)),
        h('td', {}, view[0] === 'exported' ? (j.records.length ? j.records.map((r) => h('div', {}, `${r.destination} ${r.number}`)) : 'File written')
          : ['needs_review', 'delivery_failed', 'failed'].includes(j.status) && [h('div', { class: 'sub', title: j.error || j.first_flag || '' }, j.error || j.first_flag || (j.status === 'needs_review' ? 'Ready to approve' : '')), j.errors + j.warnings > 1 && h('small', {}, [j.errors && plural(j.errors, 'error'), j.warnings && plural(j.warnings, 'warning')].filter(Boolean).join(', '))]),
        h('td', {}, h('span', { class: 'mut' }, when(j.created_at))))))),
    d.total > PAGE && h('div', { class: 'row card-foot' }, h('button', { class: 'plain', disabled: offset === 0, onclick: () => { offset -= PAGE; load(true); } }, 'Newer'),
      h('small', {}, `${offset + 1} to ${Math.min(offset + PAGE, d.total)} of ${d.total}`), h('button', { class: 'plain', disabled: offset + PAGE >= d.total, onclick: () => { offset += PAGE; load(true); } }, 'Older')) || '');
  }
  await load(true);
  every(4000, () => load(false).catch(() => {}));
}

// ------------------------------------------------------------------ review

async function review(main) {
  const id = Side.path().split('/')[2];
  const job = await api(`/api/jobs/${id}`);
  const doc = job.document;
  const editable = can('reviewer') && doc && ['needs_review', 'delivery_failed', 'exported', 'rejected'].includes(job.status)
    && !job.deliveries.some((d) => d.status === 'delivered' && ['rest', 'netsuite', 'quickbooks'].includes(d.type));
  const act = can('reviewer');
  const flags = job.flags.filter((f) => f.severity !== 'info');
  const infos = job.flags.filter((f) => f.severity === 'info');
  const errors = flags.filter((f) => f.severity === 'error').length;
  const removed = new Set();
  let lastField = '';
  let dirty = false, boxes = {}, showEmpty = false;
  document.title = `${title()} · IntakeFlow`;

  function title() {
    const k = doc && Object.keys(doc.header).find((x) => x.endsWith('_number') && doc.header[x].value);
    return k ? String(doc.header[k].value) : job.attachment_name || job.id;
  }
  // The worst flag on a field. Flags may point at header.x, lines[0].x, or an address part.
  const flagAt = (path) => {
    const hit = flags.filter((f) => f.field && (f.field === path || f.field.startsWith(path + '.')));
    return hit.some((f) => f.severity === 'error') ? 'error' : hit.length ? 'warning' : '';
  };

  // ---- editing
  const value = (path) => { const m = path.match(/^lines\[(\d+)\]\.(.+)$/); return m ? doc.lines[+m[1]][m[2]] : doc.header[path.slice(7)]; };
  function set(path, v, part) {
    const fv = value(path);
    if (part) { fv.value = { ...(fv.value || {}) }; fv.value[part] = v; if (Object.values(fv.value).every((x) => !x)) fv.value = null; } else fv.value = v;
    fv.confidence = 1; fv.evidence = null;
    touched();
  }
  function touched() {
    dirty = true;
    saveBtn.hidden = false; approveBtn.textContent = 'Save and check'; hint.textContent = 'Unsaved changes';
  }
  function parse(def, el) {
    const t = el.value.trim();
    if (t === '') return null;
    if (def.type === 'number' || def.type === 'integer') { const n = Number(t.replace(/[,$\s]/g, '')); if (!Number.isFinite(n)) { el.setCustomValidity('Enter a number'); el.reportValidity(); return undefined; } el.setCustomValidity(''); return n; }
    if (def.type === 'boolean') return t === 'yes';
    return t;
  }
  function input(def, path) {
    const fv = value(path) || { value: null, confidence: 1 };
    const cls = flagAt(path) || (fv.value !== null && fv.confidence < job.min_confidence ? 'low' : '');
    const v = fv.value;
    const tip = fv.evidence ? `On the page: ${fv.evidence}` : def.description;
    const common = { class: cls, 'data-path': path, 'aria-label': `${path.startsWith('lines') ? `Line ${+path.match(/\d+/)[0] + 1} ` : ''}${human(def.name)}`, title: tip, disabled: !editable, onfocus: () => { lastField = path; point(path); } };
    const change = (e) => { const x = parse(def, e.target); if (x !== undefined) { e.target.classList.add('changed'); set(path, x); } };
    if (def.type === 'enum' || def.type === 'boolean') {
      const opts = def.type === 'boolean' ? ['yes', 'no'] : def.enum_values;
      const cur = def.type === 'boolean' ? (v === true ? 'yes' : v === false ? 'no' : '') : v || '';
      return h('select', { ...common, onchange: change }, h('option', { value: '' }, ''), opts.map((o) => h('option', { value: o, selected: o === cur }, human(o))));
    }
    if (def.type === 'address') {
      const parts = ['name', 'line1', 'line2', 'city', 'state', 'postal_code', 'country'];
      return h('div', { class: 'addrgrid' }, parts.map((k) => h('input', { ...common, 'aria-label': `${human(def.name)} ${human(k)}`, placeholder: { line1: 'Address', line2: 'Address line 2', postal_code: 'ZIP' }[k] || human(k), title: null, value: (v && v[k]) || '', onchange: (e) => { e.target.classList.add('changed'); set(path, e.target.value.trim() || null, k); } })));
    }
    if (typeof v === 'string' && (v.includes('\n') || v.length > 60)) return h('textarea', { ...common, rows: Math.min(6, v.split('\n').length + Math.floor(v.length / 60)), value: v, onchange: change });
    return h('input', { ...common, type: def.type === 'date' ? 'date' : 'text', inputmode: def.type === 'number' || def.type === 'integer' ? 'decimal' : null, value: v ?? '', onchange: change });
  }

  // ---- the page images
  const viewer = h('section', { class: 'viewer', 'aria-label': 'Original document' });
  let zoom = 1;
  const pagesEl = h('div', {});
  const setZoom = (z) => { zoom = Math.min(3, Math.max(0.5, z)); pagesEl.querySelectorAll('.page').forEach((p) => { p.style.width = `${zoom * 94}%`; }); };
  viewer.append(h('div', { class: 'bar' }, h('button', { class: 'small', 'aria-label': 'Zoom out', onclick: () => setZoom(zoom - 0.25) }, '−'), h('button', { class: 'small', 'aria-label': 'Zoom in', onclick: () => setZoom(zoom + 0.25) }, '+'),
    job.file_stored && h('a', { href: `/api/jobs/${id}/file`, target: '_blank', rel: 'noopener' }, 'Open original')), pagesEl);
  function point(path, scroll = true) {
    pagesEl.querySelectorAll('.box.on').forEach((b) => b.classList.remove('on'));
    const hits = pagesEl.querySelectorAll(`.box[data-path="${CSS.escape(path)}"]`);
    hits.forEach((b) => b.classList.add('on'));
    if (hits[0] && scroll) {
      const r = hits[0].getBoundingClientRect(), v = viewer.getBoundingClientRect();
      if (r.top < v.top + 60 || r.bottom > v.bottom - 20 || r.left < v.left || r.right > v.right) hits[0].scrollIntoView({ block: 'center', inline: 'center', behavior: 'smooth' });
    } else if (!hits.length && scroll) {
      const fv = doc && value(path);
      if (fv && fv.page) { const pg = pagesEl.querySelector(`[data-page="${fv.page}"]`); if (pg && pagesEl.children.length > 1) pg.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); }
    }
  }
  function focusField(field) {
    if (!field) return;
    const m = field.match(/^lines\[(\d+)\]/);
    const find = () => panel.querySelector(`[data-path="${CSS.escape(field)}"]`) || panel.querySelector(`[data-match="${CSS.escape(field)}"]`)
      || (field.startsWith('header.') && panel.querySelector(`[data-path="${CSS.escape(field.split('.').slice(0, 2).join('.'))}"]`));
    let el = find();
    if (!el && !showEmpty) { showEmpty = true; draw(); el = find(); }
    el = el || (m && panel.querySelector(`[data-line="${m[1]}"] input`));
    if (el) { el.scrollIntoView({ block: 'center' }); el.focus({ preventScroll: true }); }
  }
  async function loadPages() {
    if (!job.file_stored) { pagesEl.append(h('p', { class: 'empty' }, 'The original was deleted by the retention policy.')); return; }
    const d = await api(`/api/jobs/${id}/pages`);
    boxes = d.boxes;
    for (const p of d.pages) {
      const el = h('div', { class: 'page', 'data-page': p.number }, h('img', { src: `/api/jobs/${id}/pages/${p.number}.png`, alt: `Page ${p.number}`, loading: 'lazy' }),
        !['order_content', 'unknown'].includes(p.role) && h('span', { class: 'chip tag' }, `${human(p.role)}, not read`));
      for (const [path, b] of Object.entries(boxes)) {
        if (b.page !== p.number) continue;
        for (const [x, y, w, t] of b.boxes) {
          const m = path.match(/^lines\[(\d+)\]\.(.+)$/);
          const name = m ? `Line ${+m[1] + 1}, ${human(m[2])}` : human(path.slice(7));
          const e = h('button', { class: `box ${flagAt(path) ? 'flag' : ''}`, 'data-path': path, title: name, 'aria-label': name, tabindex: -1, onclick: () => focusField(path) });
          Object.assign(e.style, { left: `${x * 100 - 0.3}%`, top: `${y * 100 - 0.2}%`, width: `${w * 100 + 0.6}%`, height: `${t * 100 + 0.4}%` });
          el.append(e);
        }
      }
      pagesEl.append(el);
    }
    setZoom(1);
  }

  // ---- matches
  function label(rec, matcher) {
    if (!rec) return ['', ''];
    const vals = Object.entries(rec).filter(([, v]) => v !== '' && v !== null && !Array.isArray(v));
    const short = matcher && matcher.split('_').map((w) => w[0]).join(''); // purchase_order: po_number
    const own = short && short.length > 1 && vals.find(([k]) => k === `${short}_number`);
    if (own) return [String(own[1]), vals.filter((v) => v !== own).slice(0, 5).map(([k, v]) => `${human(k)} ${v}`).join(', ')];
    const name = vals.find(([k]) => ['name', 'description', 'customer_name', 'companyname', 'DisplayName'].includes(k));
    const code = vals.find(([k]) => matcher && k.startsWith(matcher) && /(_id|_number|_code)$/.test(k)) || vals.find(([k]) => /(^id$|_id$|_number$|_code$|itemid|^code$)/i.test(k) && !(name && k === name[0]));
    const rest = vals.filter((v) => v !== name && v !== code).slice(0, 5);
    return [[name && name[1], code && code[1]].filter(Boolean).join(' · ') || vals.slice(0, 2).map(([, v]) => v).join(' · '), rest.map(([k, v]) => `${human(k)} ${v}`).join(', ')];
  }
  const HOW = { reviewer: 'chosen by a person', learned: 'learned from a correction', llm: 'matched by AI, please confirm' };
  function matchCell(where, compact) {
    const d = doc.match_details[where];
    const ok = d && d.status === 'matched';
    const [name] = label(ok ? d.chosen : null, where.split('.').pop());
    const st = flagAt(where);
    const text = ok ? name : d && d.status === 'missing_input' ? 'Nothing on the document to match' : d && d.status === 'ambiguous' ? 'Several possible records' : 'No record found';
    const btn = editable && h('button', { class: compact ? 'plain' : 'small', 'data-match': where, onclick: () => pick(where) }, ok ? 'Change' : 'Choose');
    return compact ? h('div', {}, st && !ok ? h('span', { class: `chip ${st}` }, text) : text, ' ', btn)
      : [h('div', { class: 'v' }, ok ? h('b', {}, name) : h('span', { class: `chip ${st || ''}` }, text), ok && h('small', {}, HOW[d.method] || 'matched against your records')), btn];
  }
  async function pick(where) {
    if (dirty && !(await save())) return;
    const m = where.match(/^(?:lines\[(\d+)\]\.)?(.+)$/);
    const found = h('div', { class: 'opts' }), rem = h('div', {});
    let chosen = null, seq = 0;
    const use = h('button', { class: 'primary', disabled: true, onclick: () => busy(use, async () => {
      const cb = rem.querySelector('input');
      await api(`/api/jobs/${id}/match`, { json: { where, record: chosen.id, remember: !!(cb && cb.checked), version: job.version } });
      d.close(); toast(cb && cb.checked ? 'Matched, and remembered for next time' : 'Matched'); render();
    }) }, 'Use this record');
    const box = h('input', { type: 'search', placeholder: 'Search your records', 'aria-label': 'Search your records', oninput: () => { clearTimeout(box.t); box.t = setTimeout(load, 200); } });
    const d = dialog(`${human(m[2])}${m[1] ? ` for line ${+m[1] + 1}` : ''}`, [box, found, rem], [use]);
    async function load() {
      const n = ++seq;
      const r = await api(`/api/jobs/${id}/match?` + new URLSearchParams({ where, q: box.value })).catch((e) => { toast(e.message, true); return null; });
      if (!r || n !== seq) return;
      chosen = null; use.disabled = true;
      fill(found, ...(r.rows.length ? r.rows.map((x) => { const [a, b] = label(x.record, m[2]); return h('button', { class: 'opt', onclick: (e) => { found.querySelectorAll('.on').forEach((o) => o.classList.remove('on')); e.currentTarget.classList.add('on'); chosen = x; use.disabled = false; } }, h('b', {}, a), h('small', {}, b)); }) : [h('p', { class: 'empty' }, 'No records match')]));
      if (r.remember && !rem.firstChild) rem.append(h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: true }), h('span', {}, `Remember this for next time: “${r.remember.value}”${r.remember.for ? ` from ${r.remember.for}` : ''}`)));
    }
    box.focus(); load();
  }

  // ---- the panel
  const panel = h('div', { class: 'scroll', oninput: () => touched() });
  const hint = h('span', { class: 'grow' });
  const saveBtn = h('button', { hidden: true, onclick: () => { dirty = false; render(); } }, 'Undo changes');
  const approveBtn = h('button', { class: 'primary', onclick: () => approve() }, job.status === 'delivery_failed' ? 'Try sending again' : 'Approve and send');

  async function save() {
    const body = { header: doc.header, lines: doc.lines.filter((_, i) => !removed.has(i)), notes: doc.notes, version: job.version };
    const r = await busy(approveBtn, () => api(`/api/jobs/${id}/document`, { json: body }));
    if (!r) return false;
    dirty = false; return true;
  }
  async function approve() {
    if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
    const bad = panel.querySelector(':invalid');
    if (bad) { bad.focus(); bad.reportValidity(); return; }
    if (dirty) { if (await save()) { toast('Saved and checked again'); render(); } return; }
    const run = (accept) => busy(approveBtn, async () => {
      const r = await api(`/api/jobs/${id}/approve`, { json: { accept_errors: accept, version: job.version } });
      if (r.status === 'delivery_failed') { toast('Approved, but it could not be delivered', true); render(); return; }
      const made = r.records.map((x) => `${x.destination} ${x.number}`).join(', ');
      toast(made ? `Created ${made}` : 'Approved and sent');
      next();
    });
    if (!errors || job.status === 'delivery_failed') { run(false); return; }
    const d = dialog(`Approve with ${plural(errors, 'open error')}?`, [h('p', {}, 'It will be sent as it is, and your name is kept in the history.'), h('ul', {}, flags.filter((f) => f.severity === 'error').map((f) => h('li', {}, f.message)))],
      [h('button', { onclick: () => d.close() }, 'Go back'), h('button', { class: 'primary', onclick: () => { d.close(); run(true); } }, 'Approve anyway')]);
  }
  function reject() {
    const why = h('input', { placeholder: 'Reason (optional)', 'aria-label': 'Reason', maxlength: 1000 });
    const btn = h('button', { class: 'primary', onclick: () => busy(btn, async () => { await api(`/api/jobs/${id}/reject`, { json: { reason: why.value, version: job.version } }); dirty = false; toast('Rejected'); d.close(); next(); }) }, 'Reject document');
    const d = dialog('Reject this document?', [h('p', {}, 'Nothing is sent. You can still edit and approve it later.'), h('p', {}, why)], [btn]);
  }
  async function next() {
    const r = await api('/api/jobs?status=needs_review&limit=2').catch(() => ({ items: [] }));
    const n = r.items.find((x) => x.id !== id);
    go(n ? `/jobs/${n.id}` : '/');
  }

  function draw() {
    const H = job.definition.header, L = job.definition.lines;
    const has = (path) => { const fv = value(path); return fv && fv.value !== null && fv.value !== ''; };
    const headShown = doc ? H.filter((f) => showEmpty || f.required || has(`header.${f.name}`) || flagAt(`header.${f.name}`)) : [];
    const colShown = doc ? L.filter((f) => showEmpty || f.required || doc.lines.some((_, i) => has(`lines[${i}].${f.name}`) || flagAt(`lines[${i}].${f.name}`))) : [];
    const hidden = doc ? H.length - headShown.length + L.length - colShown.length : 0;
    const hm = job.matchers.filter((m) => m.level === 'header' && doc && doc.match_details[m.name] && (doc.match_details[m.name].status !== 'missing_input' || flagAt(m.name)));
    const lm = job.matchers.filter((m) => m.level === 'line' && doc && doc.lines.some((_, i) => { const d = doc.match_details[`lines[${i}].${m.name}`]; return d && d.status !== 'missing_input'; }));
    const flagRow = (f) => { const m = (f.field || '').match(/^lines\[(\d+)\]\.?(.*)$/); const where = f.field && (m ? `Line ${+m[1] + 1}${m[2] ? `, ${human(m[2])}` : ''}` : human(f.field.replace(/^header\./, '')));
      return h('li', { class: f.severity }, h('button', { onclick: () => focusField(f.field) }, h('span', { class: 'sev' }, f.severity === 'error' ? 'Error' : 'Check'), h('span', {}, human(f.message.split(' ')[0]) === f.message.split(' ')[0] ? f.message : f.message.replaceAll('_', ' '), where && h('span', { class: 'where' }, where)))); };

    fill(panel, 
      h('div', { class: 'title' }, h('h1', {}, title()), chip(job.status), job.meta.part && h('span', { class: 'chip' }, `Part ${job.meta.part.number} of ${job.meta.part.of} in this file`)),
      h('p', { class: 'mut' }, [job.document_type && human(job.document_type), job.sender && `from ${job.sender}`, job.attachment_name, `received ${when(job.created_at)}`].filter(Boolean).join(' · ')),
      job.error && h('div', { class: 'note err sect' }, job.error),
      job.status === 'processing' && h('div', { class: 'note sect' }, h('span', { class: 'spin' }), ' This document is being read. The page updates by itself.'),
      job.deliveries.length > 0 && h('div', { class: 'card sect' }, job.deliveries.map((d) => h('div', { class: 'match' }, h('span', { class: 'k' }, d.destination), h('div', { class: 'v' },
        d.status === 'delivered' ? [d.url && d.url.startsWith('https://') ? h('a', { href: d.url, target: '_blank', rel: 'noopener' }, `${d.external_number || d.external_id || 'Open record'}`) : h('b', {}, d.external_number || d.external_id || 'Sent'), d.location && h('small', {}, d.location)]
          : [h('b', {}, 'Not delivered'), h('small', {}, d.message, d.retryable && ' It is tried again automatically.')]), h('span', { class: `chip ${d.status}` }, d.status === 'delivered' ? 'Delivered' : 'Failed')))),
      flags.length > 0 && job.status !== 'exported' && h('section', { class: 'sect' }, h('div', { class: 'sh' }, h('h2', {}, `${plural(flags.length, 'thing')} to check`)), h('ul', { class: 'flags' }, [...flags].sort((a, b) => (a.severity === 'error' ? 0 : 1) - (b.severity === 'error' ? 0 : 1)).map(flagRow))),
      doc && !flags.length && job.status === 'needs_review' && h('div', { class: 'note ok sect' }, 'Everything checks out now. Approve to send it.'),
      feedbackSection(),
      hm.length > 0 && h('section', { class: 'sect' }, h('div', { class: 'sh' }, h('h2', {}, 'Your records')), h('div', { class: 'card' }, hm.map((m) => h('div', { class: 'match' }, h('span', { class: 'k' }, human(m.name)), matchCell(m.name))))),
      doc && h('section', { class: 'sect' }, h('div', { class: 'sh' }, h('h2', {}, 'Details'), (hidden > 0 || showEmpty) && h('button', { class: 'plain', onclick: () => { showEmpty = !showEmpty; draw(); } }, showEmpty ? 'Hide empty fields' : `Show ${plural(hidden, 'empty field')}`)),
        h('div', { class: 'fields' }, headShown.map((f) => { const wrap = f.type === 'address' ? 'div' : 'label'; return h(wrap, { class: `f ${f.type === 'address' ? 'addr' : ''}` }, h('span', {}, human(f.name)), input(f, `header.${f.name}`)); }))),
      doc && L.length > 0 && h('section', { class: 'sect' }, h('div', { class: 'sh' }, h('h2', {}, plural(doc.lines.length, 'line'))),
        h('div', { class: 'card lines' }, h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, '#'), lm.map((m) => h('th', {}, human(m.name))), colShown.map((f) => h('th', {}, human(f.name))), editable && h('th', {}, h('span', { class: 'mut' }, '')))),
          h('tbody', {}, doc.lines.map((ln, i) => { const sev = flags.filter((f) => (f.field || '').startsWith(`lines[${i}]`)); return h('tr', { 'data-line': i, class: [removed.has(i) && 'gone', sev.some((f) => f.severity === 'error') ? 'err' : sev.length ? 'warn' : ''].filter(Boolean).join(' ') },
            h('td', { class: 'n' }, String(i + 1)), lm.map((m) => h('td', { class: 'mc' }, doc.match_details[`lines[${i}].${m.name}`] ? matchCell(`lines[${i}].${m.name}`, true) : '')),
            colShown.map((f) => h('td', { class: `w-${f.name} ${/(number|code|name|insurer|goods)$/.test(f.name) ? 'w-long' : ''}` }, input(f, `lines[${i}].${f.name}`))),
            editable && h('td', {}, h('button', { class: 'plain', onclick: () => { removed.has(i) ? removed.delete(i) : removed.add(i); touched(); draw(); } }, removed.has(i) ? 'Restore' : 'Remove'))); })))),
        editable && h('button', { class: 'plain', onclick: () => { doc.lines.push(Object.fromEntries(L.map((f) => [f.name, { value: null, confidence: 1, page: null, evidence: null }]))); showEmpty = true; touched(); draw(); } }, 'Add a line')),
      job.siblings.length > 0 && h('section', { class: 'sect' }, h('div', { class: 'sh' }, h('h2', {}, 'Arrived together')), h('div', { class: 'card' }, job.siblings.map((x) => h('div', { class: 'match' }, h('a', { class: 'v', href: `/jobs/${x.id}` }, `${human(x.document_type || 'document')} ${x.number || x.attachment}`), chip(x.status))))),
      (infos.length > 0 || (doc && doc.notes)) && h('section', { class: 'sect' }, h('details', {}, h('summary', {}, 'Notes from reading'), doc && doc.notes && h('p', {}, doc.notes), h('ul', {}, infos.map((f) => h('li', {}, f.message))))),
      h('section', { class: 'sect' }, h('details', {}, h('summary', {}, 'History'), h('ul', { class: 'hist' }, job.events.map(eventRow)))),
      readWith(),
      doc && h('p', { class: 'sect' }, h('a', { href: `/api/jobs/${id}/output`, target: '_blank' }, 'Download the export file')));
  }
  // ---- feedback
  const pathName = (p) => { const m = (p || '').match(/^lines\[(\d+)\]\.(.+)$/); return m ? `Line ${+m[1] + 1}, ${human(m[2]).toLowerCase()}` : p === 'lines' ? 'Number of lines' : human((p || '').replace(/^header\./, '')); };
  const plain = (v) => (v === null || v === undefined || v === '' ? 'empty' : v === true ? 'yes' : v === false ? 'no' : typeof v === 'object' ? Object.values(v).filter(Boolean).join(', ') : String(v));
  function changeList(list) {
    return h('ul', { class: 'changes' }, list.slice(0, 30).map((c) => h('li', {}, h('span', { class: 'k' }, pathName(c.field)), h('span', {}, h('s', {}, plain(c.before)), ' → ', h('b', {}, plain(c.after))))), list.length > 30 && h('li', { class: 'mut' }, `and ${list.length - 30} more`));
  }
  function pointRow(f) {
    const st = f.status === 'waiting' ? h('span', { class: 'chip' }, h('span', { class: 'spin' }), 'Being read') : f.status === 'failed' ? h('span', { class: 'chip failed' }, 'Not read yet')
      : f.followed ? h('span', { class: 'chip ok' }, 'Followed') : h('span', { class: 'chip warning' }, f.followed === false ? 'Not followed' : 'No answer');
    return h('li', {}, h('div', { class: 'said' }, h('span', { class: 'growing' }, h('b', {}, f.field ? `${pathName(f.field)}: ` : ''), f.text, h('small', {}, `${f.by}, ${when(f.at)}`)), st),
      f.answer && h('p', { class: 'answer' }, f.answer), f.error && h('p', { class: 'answer' }, `${f.error}. The earlier reading was kept.`),
      f.status === 'done' && (f.rule ? h('small', {}, 'Kept as a rule in ', h('a', { href: `/instructions?file=${f.rule.file}` }, f.rule.file)) : can('admin') && h('button', { class: 'plain', onclick: () => keep(f) }, 'Keep as a rule for all documents')));
  }
  function keep(f) {
    const name = (f.field || '').split('.').filter((x) => !x.startsWith('lines[') && x !== 'header')[0] || '';
    const all = [...new Set([...job.definition.header, ...job.definition.lines].map((x) => x.name))];
    const about = h('select', {}, h('option', { value: '' }, 'The whole document'), all.map((n) => h('option', { value: n, selected: n === name }, human(n))));
    const words = h('textarea', { rows: 4, maxlength: 2000, value: f.text });
    const btn = h('button', { class: 'primary', onclick: () => busy(btn, async () => { await api(`/api/jobs/${id}/feedback/${f.id}/rule`, { json: { text: words.value, field: about.value || null } }); d.close(); toast('Added to field-rules.md. The next document is read with it.'); render(); }) }, 'Add rule');
    const d = dialog('Keep as a rule', [h('p', {}, 'Word it so that it is right for every document, not only this one.'), h('label', { class: 'field' }, 'Rule', words), h('label', { class: 'field' }, 'It is about', about)], [btn]);
  }
  const draft = { text: '', field: null, type: '' };
  function feedbackBox() {
    const say = h('textarea', { rows: 3, maxlength: 2000, value: draft.text, placeholder: 'For example: the order number is the one beside “Your reference”, not the one at the top', 'aria-label': 'What is wrong', oninput: (e) => { e.stopPropagation(); draft.text = say.value; btn.disabled = !say.value.trim() && !draft.type; } });
    const paths = [...job.definition.header.map((f) => `header.${f.name}`), ...(doc ? doc.lines.flatMap((_, i) => (i < 60 ? job.definition.lines.map((f) => `lines[${i}].${f.name}`) : [])) : [])];
    const about = h('select', { 'aria-label': 'What it is about', oninput: (e) => e.stopPropagation(), onchange: () => { draft.field = about.value; } }, h('option', { value: '' }, 'The whole document'), paths.map((p) => h('option', { value: p, selected: p === (draft.field ?? '') }, pathName(p))));
    say.addEventListener('focus', () => { if (draft.field === null && lastField) { about.value = lastField; draft.field = about.value; } });
    const type = me.document_types.length > 1 && h('select', { 'aria-label': 'Kind of document', oninput: (e) => e.stopPropagation(), onchange: () => { draft.type = type.value === job.document_type ? '' : type.value; btn.disabled = !say.value.trim() && !draft.type; } },
      !job.document_type && h('option', { value: '' }, 'Kind of document'), me.document_types.map((t) => h('option', { value: t, selected: t === (draft.type || job.document_type) }, human(t))));
    const btn = h('button', { disabled: !draft.text.trim() && !draft.type, onclick: () => { again(btn, { points: say.value.trim() ? [{ text: say.value, field: about.value || null }] : [], document_type: draft.type || null }); } }, 'Read again with this');
    return h('div', { class: 'card pad feedbackbox' }, say, h('div', { class: 'row' }, h('label', {}, 'About ', about), type && h('label', {}, 'It is a ', type), h('span', { class: 'growing' }), btn));
  }
  const again = (btn, body) => busy(btn, async () => { const r = dirty ? await save() : true; if (!r) return; const now = await api(`/api/jobs/${id}`); await api(`/api/jobs/${id}/feedback`, { json: { ...body, version: now.version } }); dirty = false; toast(body.points && body.points.length ? 'Thank you. The document is read again with your feedback.' : 'The document is read again'); render(); });
  function feedbackSection() {
    const canSay = act && job.file_stored && (editable || (!doc && ['failed', 'ignored', 'rejected'].includes(job.status)));
    const lr = job.meta.last_reading, reading = job.status === 'processing';
    if (!canSay && !job.feedback.length && !lr) return null;
    return h('section', { class: 'sect feedback' }, h('div', { class: 'sh' }, h('h2', {}, job.feedback.length ? 'Your feedback' : 'Something wrong?')),
      job.feedback.length > 0 && h('ul', { class: 'points card' }, job.feedback.map(pointRow)),
      lr && !reading && h('div', { class: `note ${lr.changes.length ? 'ok' : ''}` }, h('b', {}, lr.changes.length ? `The new reading changed ${plural(lr.changes.length, 'value')}` : 'The new reading gave the same values'), lr.changes.length > 0 && changeList(lr.changes)),
      canSay && [h('p', { class: 'mut' }, doc ? 'Say it in your own words and the document is read again. Or correct a value yourself below.' : 'Say what this document is and it is read again.'), feedbackBox()]);
  }
  function readWith() {
    const used = Object.entries(job.meta.instructions || {}), now = job.instructions_now;
    const old = doc && !['processing'].includes(job.status) && JSON.stringify(used.sort()) !== JSON.stringify(Object.entries(now).sort());
    return doc && (used.length > 0 || old) && h('p', { class: 'mut sect' }, used.length ? `Read with ${used.map(([n, v]) => `${n} (version ${v})`).join(' and ')}.` : 'Read without written instructions.', old && ' The instructions have changed since.');
  }
  function eventRow(e) {
    const WHAT = { extracted: 'Read', exported: 'Sent', held_for_review: 'Held for review', edited: 'Edited', matched_by_hand: 'Record chosen by hand', rejected: 'Rejected', failed: 'Failed', delivery_failed: 'Could not be delivered', read_again: 'Asked to read again', feedback: 'Feedback', reread_failed: 'Could not be read again, earlier reading kept', kept_as_rule: 'Kept as a rule', ignored: 'Ignored', original_deleted: 'Original deleted by the retention policy' };
    let d = e.detail;
    if (typeof d === 'string') { try { d = JSON.parse(d); } catch (_) { /* plain text */ } }
    const more = !d ? '' : typeof d === 'string' ? d : d.changed ? `Changed ${d.changed.map((x) => human(x.replace(/^header\./, '').replace(/lines\[(\d+)\]\./, (_, n) => `line ${+n + 1} `))).join(', ') || 'nothing'}` : d.where ? human(d.where) + (d.remembered ? ', remembered' : '') : d.points ? d.points.join(' / ') : d.file ? `${d.file}, version ${d.version}` : d.reason || '';
    return h('li', {}, h('time', {}, when(e.at)), h('div', {}, h('b', {}, WHAT[e.action] || human(e.action)), ` by ${e.actor}`, more && h('div', { class: 'mut' }, more)));
  }

  if (doc && !approveBtn.disabled) hint.textContent = job.status === 'needs_review' && !errors ? 'Ready to approve' : '';
  draw();
  const canApprove = act && doc && ['needs_review', 'delivery_failed'].includes(job.status);
  const bar = h('div', { class: 'actions' }, hint, saveBtn,
    act && ['failed', 'needs_review', 'ignored', 'rejected'].includes(job.status) && job.file_stored && h('button', { onclick: (e) => again(e.target, {}) }, 'Read again'),
    act && ['needs_review', 'failed', 'delivery_failed'].includes(job.status) && h('button', { class: 'danger', onclick: reject }, 'Reject'),
    (canApprove || editable) && approveBtn);
  if (!canApprove && editable) { approveBtn.hidden = true; const seen = new MutationObserver(() => { approveBtn.hidden = !dirty; }); seen.observe(hint, { childList: true, characterData: true, subtree: true }); }
  fill(main, h('div', { class: 'review' }, viewer, h('section', { class: 'panel', 'aria-label': 'What was read' }, panel, bar)));
  leaving = () => !dirty || window.confirm('Leave without saving your changes?');
  window.onbeforeunload = () => (dirty ? 'unsaved' : undefined);
  main.onkeydown = (e) => { if ((e.metaKey || e.ctrlKey) && e.key === 'Enter' && canApprove) { e.preventDefault(); approve(); } };
  if (['processing', 'received'].includes(job.status)) {
    every(2500, async () => { const j = await api(`/api/jobs/${id}`).catch(() => null); if (j && j.status !== job.status) { toast(j.feedback.some((x) => x.status === 'failed') ? 'It could not be read again' : 'Finished reading', j.feedback.some((x) => x.status === 'failed')); render(); } });
  }
  await loadPages().catch((e) => pagesEl.append(h('p', { class: 'empty' }, e.message)));
}

// ------------------------------------------------------------------ dashboard

async function dashboard(main) {
  const days = +(new URLSearchParams(location.search).get('days') || 30);
  const d = await api(`/api/stats?days=${days}`);
  const pct = (a, b) => (b ? `${Math.round((100 * a) / b)}%` : '–');
  const tile = (label, value, note) => h('div', { class: 'card tile' }, h('small', {}, label), h('b', {}, value), h('small', {}, note));
  const hrs = d.minutes_saved < 90 ? `${d.minutes_saved} min` : `${(d.minutes_saved / 60).toFixed(1)} h`;
  fill(main, 
    h('div', { class: 'head' }, h('h1', {}, 'Dashboard'), h('div', { class: 'tabs', role: 'group', 'aria-label': 'Period' }, [7, 30, 90].map((n) => h('button', { class: n === days ? 'on' : '', 'aria-pressed': String(n === days), onclick: () => go(`/dashboard?days=${n}`) }, `${n} days`)))),
    h('div', { class: 'tiles' },
      tile('Documents read', String(d.documents), d.ignored ? `${plural(d.ignored, 'other')} ignored` : `last ${days} days`),
      ...(d.approve_every_document ? [
        tile('Right the first time', pct(d.right_first_time, d.exported), `${d.right_first_time} of ${plural(d.exported, 'approved document')}, no correction or feedback`),
        tile('Feedback', String(d.feedback.points), `${d.feedback.followed} followed, ${d.feedback.kept_as_rules} kept as rules`)] : [
        tile('Sent without a person', pct(d.straight_through, d.documents), `${d.straight_through} of ${plural(d.documents, 'document')}`),
        tile('Time saved', hrs, `counts untouched documents, ${d.minutes_per_document} min each`)]),
      tile('Waiting for a person', String(d.waiting), h('a', { href: '/' }, 'Open the list')),
      d.cost_per_document !== null && tile('Model cost per document', `$${d.cost_per_document.toFixed(3)}`, `estimate, $${d.cost_usd.toFixed(2)} in total${d.median_seconds ? `, ${d.median_seconds} s to read` : ''}`)),
    h('section', { class: 'card pad' }, h('h2', {}, 'Documents per day'), volume(d.by_day)),
    h('div', { class: 'two' },
      h('section', { class: 'card pad' }, h('h2', {}, 'What held documents up'), bars(d.held_for.map((x) => [x.code === 'extractor_note' ? 'Unclear on the page' : human(x.code), x.count]), 'Nothing was held in this period.')),
      h('section', { class: 'card pad' }, h('h2', {}, 'Fields people corrected'), bars(d.corrected_fields.map((x) => [`${human(x.field)}${me.document_types.length > 1 ? ` (${human(x.document_type).toLowerCase()})` : ''}`, x.count]), 'Nobody corrected anything in this period.'))),
    h('section', { class: 'card tablewrap sect' }, h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, 'Document type'), ['Documents', 'Sent', 'Without a person', 'After corrections'].map((t) => h('th', { class: 'num' }, t)))),
      h('tbody', {}, d.by_type.map((t) => h('tr', {}, h('td', {}, human(t.document_type)), [t.documents, t.exported, t.straight_through, t.edited].map((n) => h('td', { class: 'num' }, String(n)))))))));
}
function bars(rows, none) {
  if (!rows.length) return h('p', { class: 'mut' }, none);
  const max = Math.max(...rows.map((r) => r[1]));
  return h('div', {}, rows.map(([k, n]) => { const t = h('div', { class: 't' }); t.style.width = `${(100 * n) / max}%`; return h('div', { class: 'hbar' }, h('span', {}, k), h('div', {}, t), h('span', { class: 'num' }, String(n))); }));
}
function volume(rows) {
  const KEYS = [['straight_through', 'Sent without a person', 'c1'], ['reviewed', 'Sent after review', 'c2'], ['open', 'Waiting', 'c3']];
  const W = 1000, H = 220, L = 34, B = 22, total = (r) => KEYS.reduce((a, [k]) => a + r[k], 0);
  const top = Math.max(4, ...rows.map(total)), step = Math.max(1, Math.ceil(top / 4)), max = Math.ceil(top / step) * step;
  const y = (v) => (H - B) * (1 - v / max) + 4, bw = (W - L) / rows.length, w = Math.min(24, bw * 0.66);
  const day = (x) => new Date(x + 'T12:00:00').toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
  const svg = s('svg', { viewBox: `0 0 ${W} ${H + 4}`, role: 'img', 'aria-label': 'Documents per day' });
  for (let v = 0; v <= max; v += step) { const t = s('text', { x: L - 8, y: y(v) + 4, 'text-anchor': 'end' }); t.textContent = v; svg.append(s('line', { class: 'g', x1: L, x2: W, y1: y(v), y2: y(v) }), t); }
  const wrap = h('div', { class: 'chart' }), tip = h('div', { class: 'tip', hidden: true });
  rows.forEach((r, i) => {
    const x = L + i * bw + (bw - w) / 2;
    let base = 0;
    const used = KEYS.filter(([k]) => r[k]);
    used.forEach(([k, , c], j) => {
      const y1 = y(base + r[k]), y0 = y(base) - (j ? 2 : 0), ht = Math.max(1, y0 - y1), last = j === used.length - 1, rr = last ? Math.min(4, ht, w / 2) : 0;
      svg.append(s('path', { class: c, d: `M${x},${y0}V${y1 + rr}Q${x},${y1} ${x + rr},${y1}H${x + w - rr}Q${x + w},${y1} ${x + w},${y1 + rr}V${y0}Z` }));
      base += r[k];
    });
    if (i % Math.ceil(rows.length / 10) === 0) { const t = s('text', { x: L + i * bw + bw / 2, y: H + 2, 'text-anchor': 'middle' }); t.textContent = day(r.date); svg.append(t); }
    const show = () => { tip.hidden = false; fill(tip, h('b', {}, day(r.date)), ...KEYS.map(([k, n]) => h('div', {}, `${n}: ${r[k]}`))); const px = ((L + i * bw + bw / 2) / W) * wrap.clientWidth; tip.style.top = '0'; tip.style.left = `${Math.min(px + 12, wrap.clientWidth - tip.offsetWidth)}px`; if (px > wrap.clientWidth / 2) tip.style.left = `${Math.max(0, px - tip.offsetWidth - 12)}px`; };
    svg.append(s('rect', { class: 'hit', x: L + i * bw, y: 0, width: bw, height: H - B + 4, tabindex: 0, 'aria-label': `${day(r.date)}: ${total(r)} documents`, onmouseenter: show, onfocus: show, onmouseleave: () => { tip.hidden = true; }, onblur: () => { tip.hidden = true; } }));
  });
  wrap.append(h('div', { class: 'legend' }, KEYS.map(([, n, c]) => h('span', {}, h('i', { class: c }), n))), svg, tip,
    h('details', {}, h('summary', { class: 'mut' }, 'Show as a table'), h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, 'Day'), KEYS.map(([, n]) => h('th', { class: 'num' }, n)))), h('tbody', {}, [...rows].reverse().filter(total).map((r) => h('tr', {}, h('td', {}, day(r.date)), KEYS.map(([k]) => h('td', { class: 'num' }, String(r[k])))))))));
  return wrap;
}

// ------------------------------------------------------------------ learned matches

async function learned(main) {
  const rows = await api('/api/learned');
  fill(main, h('div', { class: 'head' }, h('div', {}, h('h1', {}, 'Learned matches'), h('p', { class: 'mut' }, 'When someone picks a record and ticks “remember”, IntakeFlow uses it for the same text next time. Remove one that is wrong and it stops at once.'))),
    h('div', { class: 'card tablewrap' }, rows.length ? h('table', {}, h('thead', {}, h('tr', {}, ['On the document', 'Record', 'Taught by', 'Times used', ''].map((t) => h('th', {}, t)))),
      h('tbody', {}, rows.map((r) => h('tr', {}, h('td', {}, h('b', {}, r.input || r.value), h('div', { class: 'mut' }, [human(r.field.split('.').pop()), r.scope && r.scope.split('=').map((x, i) => (i ? x : human(x))).join(' ')].filter(Boolean).join(' · '))),
        h('td', {}, r.shown || '', h('div', { class: 'mut' }, Object.values(r.row || {}).join(' · '))), h('td', {}, r.by, h('div', { class: 'mut' }, when(r.created_at))), h('td', {}, String(r.uses)),
        h('td', {}, can('reviewer') && h('button', { class: 'small danger', onclick: (e) => busy(e.target, async () => { await api(`/api/learned/${r.id}`, { method: 'DELETE' }); toast('Removed'); render(); }) }, 'Remove'))))))
      : h('div', { class: 'empty' }, h('b', {}, 'Nothing learned yet'), 'Choose a record while reviewing a document and tick “remember”.')));
}

// ------------------------------------------------------------------ settings

function rename() {
  const name = h('input', { required: true, maxlength: 60, value: me.tenant });
  const btn = h('button', { class: 'primary', form: 'rename' }, 'Save');
  const form = h('form', { id: 'rename', onsubmit: (e) => { e.preventDefault(); busy(btn, async () => { await api(`/api/tabs/${Side.base.split('/')[2]}`, { method: 'PATCH', json: { name: name.value } }); await start(); }); } }, h('label', { class: 'field' }, 'Name', name));
  dialog('Rename this tab', form, [btn]);
  name.select();
}

async function settings(main) {
  const [c, users, keys] = await Promise.all([api('/api/settings'), can('admin') ? api('/api/users') : [], can('admin') ? api('/api/keys') : []]);
  const admin = can('admin');
  const section = (title, note, ...kids) => h('section', { class: 'sect' }, h('div', { class: 'sh' }, h('div', {}, h('h2', {}, title), note && h('small', {}, note))), kids);
  const table = (head, rows) => h('div', { class: 'card tablewrap' }, h('table', {}, h('thead', {}, h('tr', {}, head.map((t) => h('th', {}, t)))), h('tbody', {}, rows)));
  const roles = (cur, onchange, all = true) => h('select', { 'aria-label': 'Role', onchange }, ['viewer', 'reviewer', all && 'admin'].filter(Boolean).map((r) => h('option', { value: r, selected: r === cur }, { viewer: 'Can view', reviewer: 'Can review', admin: 'Administrator' }[r])));
  const days = (n, what) => (n === null ? `${what} are kept until you delete them` : `${what} are deleted after ${plural(n, 'day')}`);

  function upload(t) {
    const f = h('input', { type: 'file', accept: '.csv', hidden: true, onchange: () => busy(null, async () => { const form = new FormData(); form.append('file', f.files[0]); const r = await api(`/api/reference/${t.name}`, { method: 'PUT', form }); toast(`${human(t.name)}: ${r.rows} rows loaded`); render(); }) });
    return [h('button', { class: 'small', onclick: () => f.click() }, 'Replace'), f];
  }
  function addUser() {
    const form = h('form', { onsubmit: (e) => { e.preventDefault(); const b = Object.fromEntries(new FormData(form)); if (!b.password) delete b.password; busy(btn, async () => { await api('/api/users', { json: b }); d.close(); toast(`${b.email} can sign in now`); await start(); }); } },
      h('label', { class: 'field' }, 'Name', h('input', { name: 'name' })), h('label', { class: 'field' }, 'Email', h('input', { name: 'email', type: 'email', required: true })),
      h('label', { class: 'field' }, 'Password (at least 12 characters)', h('input', { name: 'password', type: 'password', minlength: 12, autocomplete: 'new-password' })),
      h('label', { class: 'field' }, 'Role', h('select', { name: 'role' }, (users.length ? ['reviewer', 'viewer', 'admin'] : ['admin']).map((r) => h('option', { value: r }, { viewer: 'Can view', reviewer: 'Can review', admin: 'Administrator' }[r])))));
    const btn = h('button', { class: 'primary', onclick: () => form.requestSubmit() }, 'Add person');
    const d = dialog('Add a person', [!users.length && h('div', { class: 'note' }, 'This is the first account. From now on everyone has to sign in.'), form], [btn]);
  }
  function addKey() {
    const name = h('input', { required: true, placeholder: 'For example: Celigo' }), role = roles('reviewer', null, false);
    const btn = h('button', { class: 'primary', onclick: () => busy(btn, async () => { const r = await api('/api/keys', { json: { name: name.value, role: role.value } }); d.close();
      const k = dialog('Copy this key now', [h('p', {}, 'It is not shown again. Send it as “Authorization: Bearer” with every request.'), h('div', { class: 'secret' }, r.key)], [h('button', { class: 'primary', onclick: () => navigator.clipboard.writeText(r.key).then(() => toast('Copied')) }, 'Copy')]);
      k.addEventListener('close', () => render()); }) }, 'Create key');
    const d = dialog('New API key', [h('label', { class: 'field' }, 'What will use it', name), h('label', { class: 'field' }, 'It can', role)], [btn]);
  }
  function setPassword(u) {
    const p = h('input', { type: 'password', minlength: 12, autocomplete: 'new-password' });
    const old = u.me && h('input', { type: 'password', autocomplete: 'current-password' });
    const btn = h('button', { class: 'primary', onclick: () => busy(btn, async () => { if (u.me) await api('/api/password', { json: { current: old.value, new: p.value } }); else await api(`/api/users/${u.id}`, { method: 'PATCH', json: { password: p.value } }); d.close(); toast('Password changed. Other sessions were signed out.'); }) }, 'Change password');
    const d = dialog(`New password for ${u.email}`, [old && h('label', { class: 'field' }, 'Current password', old), h('label', { class: 'field' }, 'New password (at least 12 characters)', p)], [btn]);
  }
  const patch = (u, body) => async () => { await busy(null, () => api(`/api/users/${u.id}`, { method: 'PATCH', json: body() })); render(); };

  fill(main, h('div', { class: 'head' }, h('div', {}, h('h1', {}, 'Settings'), h('p', { class: 'mut' }, `${c.tenant} · IntakeFlow ${c.version}`)), Side.base && admin && h('button', { onclick: rename }, 'Rename this tab')),
    c.reference_error && h('div', { class: 'note err' }, `Your reference data could not be refreshed, so the last good copy is used: ${c.reference_error}`),
    section('Documents', null, table(['Type', 'What it is', 'Goes to'], c.document_types.map((t) => h('tr', {}, h('td', {}, h('b', {}, human(t.name)), h('div', { class: 'mut' }, `${t.header_fields} fields, ${t.line_fields} per line`)), h('td', {}, t.description), h('td', {}, t.destinations.join(', ')))))),
    c.sources.length > 0 && section('Inboxes', null, table(['Inbox', 'Last check'], c.sources.map((x) => h('tr', {}, h('td', {}, x.name), h('td', {}, x.status ? [x.status.ok ? h('span', { class: 'chip ok' }, 'Working') : h('span', { class: 'chip error' }, 'Problem'), ' ', x.status.ok ? when(x.status.at) : x.status.error] : 'Not checked yet'))))),
    section('Reference data', 'The records documents are matched against.', table(['Table', 'Rows', 'Updated', ''], c.tables.map((t) => h('tr', {}, h('td', {}, human(t.name), h('div', { class: 'mut' }, { csv: 'CSV file', xlsx: 'Excel file', sql: 'Database', http: 'Web address', netsuite: 'NetSuite', quickbooks: 'QuickBooks' }[t.source])), h('td', {}, String(t.rows)), h('td', {}, t.updated_at ? when(t.updated_at * 1000) : ''), h('td', {}, t.can_upload && h('div', { class: 'row' }, h('a', { href: `/api/reference/${t.name}.csv`, target: '_blank' }, 'Download'), admin && upload(t))))))),
    c.connections.length > 0 && section('Connections', null, table(['Connection', 'Type', ''], c.connections.map((x) => { const out = h('span', { class: 'mut' }); return h('tr', {}, h('td', {}, x.name), h('td', {}, x.type), h('td', {}, h('div', { class: 'row' }, admin && h('button', { class: 'small', onclick: (e) => busy(e.target, async () => { out.textContent = 'Testing…'; const r = await api(`/api/connections/${x.name}/test`, { method: 'POST' }); out.textContent = r.message; out.className = r.ok ? 'chip ok' : 'mut'; }) }, 'Test'), out))); }))),
    admin && section('People', null, users.length ? table(['Person', 'Role', 'Last signed in', ''], users.map((u) => h('tr', {}, h('td', {}, u.name, h('div', { class: 'mut' }, u.email)), h('td', {}, roles(u.role, (e) => patch(u, () => ({ role: e.target.value }))())), h('td', {}, u.last_login ? when(u.last_login) : 'Never'),
      h('td', {}, h('div', { class: 'row' }, h('button', { class: 'small', onclick: () => setPassword(u) }, 'Password'), !u.me && h('button', { class: 'small', onclick: patch(u, () => ({ active: !u.active })) }, u.active ? 'Turn off' : 'Turn on')))))) : h('div', { class: 'note' }, 'No accounts yet, so anyone using this computer can open IntakeFlow. Add yourself before you share it.'), h('p', { class: 'row' }, h('button', { onclick: addUser }, 'Add a person'))),
    admin && section('API keys', 'For other systems that send documents or read results.', keys.length > 0 && table(['Name', 'Role', 'Last used', ''], keys.map((k) => h('tr', {}, h('td', {}, k.name), h('td', {}, k.role === 'viewer' ? 'Can view' : 'Can review'), h('td', {}, k.last_used ? when(k.last_used) : 'Never'), h('td', {}, h('button', { class: 'small danger', onclick: (e) => busy(e.target, async () => { await api(`/api/keys/${k.id}`, { method: 'DELETE' }); toast('Key turned off'); render(); }) }, 'Turn off'))))), h('p', { class: 'row' }, h('button', { onclick: addKey }, 'Create a key'))),
    section('How it runs', null, h('div', { class: 'card pad' }, h('p', {}, `Reads with ${c.model.name} (${c.model.provider}). Second reading: ${c.model.second_reading}.`),
      h('p', {}, `${days(c.retention.originals_days, 'Originals')}. ${days(c.retention.data_days, 'Extracted values and history')}. Documents waiting for a person are never deleted.`), h('p', {}, `Data is stored in ${c.database}. ${plural(c.rules.length, 'check')} run on every document.`))));
}

start();
