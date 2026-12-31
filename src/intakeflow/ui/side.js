// The rail on the left of every page: the clients (tabs.py), the pages of the open one, and who is signed in.
// Also the addresses inside a tab: /tab/<id>/... instead of /...
'use strict';
const Side = (() => {
  const BASE = (/^\/tab\/[a-z0-9-]+(?=\/|$)/.exec(location.pathname) || [''])[0];
  /** An address of this app as it is called inside the open tab. Calling it twice changes nothing. */
  const at = (path) => (!BASE || !path.startsWith('/') || /^\/(tab|ui|auth)\//.test(path) ? path : BASE + path);
  const path = () => location.pathname.slice(BASE.length) || '/';
  const el = (tag, cls, ...kids) => { const e = document.createElement(tag); if (cls) e.className = cls; e.append(...kids.filter(Boolean)); return e; };
  const KEY = 'intakeflow.side';
  let folded = false;
  try { folded = localStorage.getItem(KEY) === 'hidden'; } catch { /* storage is off: the rail is open */ }

  const ICONS = { // 20 by 20, drawn with one line
    add: 'M10 13V4M6.5 7.5 10 4l3.5 3.5M4 12.5V16h12v-3.5',
    instructions: 'M5 3h7l3 3v11H5zM8 9h4M8 12h4',
    approve: 'M4 4h12v12H4zM7 10l2.2 2.2L13 8',
    layouts: 'M3.5 4h5v5h-5zM11.5 4h5v5h-5zM3.5 12h5v4h-5zM11.5 12h5v4h-5z',
    dashboard: 'M4 16V9M10 16V4M16 16v-5M3 16.5h14',
    learned: 'M7 6H5a3 3 0 0 0 0 7h2M13 6h2a3 3 0 0 1 0 7h-2M7 9.5h6',
    settings: 'M3 6h8M15 6h2M3 14h2M9 14h8M13 4v4M7 12v4',
    fold: 'M12.5 5 7.5 10l5 5', open: 'M7.5 5l5 5-5 5',
  };
  function icon(name) {
    const NS = 'http://www.w3.org/2000/svg', s = document.createElementNS(NS, 'svg'), p = document.createElementNS(NS, 'path');
    for (const [k, v] of Object.entries({ viewBox: '0 0 20 20', 'aria-hidden': 'true' })) s.setAttribute(k, v);
    p.setAttribute('d', ICONS[name]);
    s.append(p);
    return s;
  }
  /** The pages this person can open. */
  function pages(me) {
    const p = path();
    return [me.role !== 'viewer' && ['/add', 'Add documents', 'add'], ['/instructions', 'Instructions', 'instructions'], ['/', 'Approve', 'approve'], ['/layouts', 'Layouts', 'layouts'],
      ['/dashboard', 'Dashboard', 'dashboard'], me.matching && ['/learned', 'Learned matches', 'learned'], ['/settings', 'Settings', 'settings']]
      .filter(Boolean).map(([href, label, pic]) => ({ href, label, pic, on: href === '/' ? p === '/' || p.startsWith('/jobs/') : p === href }));
  }
  const count = (n) => { const c = el('small', '', String(n)); c.title = `${n} to do`; return c; };

  /** `me`: the answer of /api/session, or null when nobody is signed in. `onAdd` opens the dialog for a new tab, for administrators. */
  function draw(me, onAdd) {
    const old = document.getElementById('side'), scrolled = old ? old.scrollTop : 0;
    if (old) old.remove();
    document.body.classList.toggle('with-side', !!me);
    document.body.classList.toggle('side-hidden', !!me && folded);
    if (!me) return;

    const mark = el('img');
    mark.src = '/ui/icon.svg'; mark.alt = '';
    const brand = el('a', 'brand', mark, el('span', '', 'IntakeFlow'));
    brand.href = at('/'); brand.setAttribute('aria-label', 'IntakeFlow');
    const toggle = el('button', 'plain toggle', icon(folded ? 'open' : 'fold'));
    toggle.title = folded ? 'Show the sidebar' : 'Hide the sidebar';
    toggle.setAttribute('aria-label', toggle.title);
    toggle.setAttribute('aria-expanded', String(!folded));
    toggle.addEventListener('click', () => { folded = !folded; try { localStorage.setItem(KEY, folded ? 'hidden' : 'shown'); } catch { /* not remembered */ } draw(me, onAdd); document.querySelector('#side .toggle').focus(); });

    const clients = el('nav', 'clients');
    clients.setAttribute('aria-label', 'Tabs');
    for (const t of me.tabs) {
      const here = (t.id ? `/tab/${t.id}` : '') === BASE;
      const a = el('a', here ? 'on' : '', el('span', '', t.name), !here && t.todo > 0 && count(t.todo));
      a.href = t.id ? `/tab/${t.id}/` : '/';
      a.target = '_self'; // another tab is another workspace: the page is loaded afresh
      if (here) a.setAttribute('aria-current', 'true');
      clients.append(a);
    }
    const add = onAdd && el('button', 'plain add', '+ Add a tab');
    if (add) add.addEventListener('click', onAdd);

    const main = el('nav', 'pages');
    main.setAttribute('aria-label', 'Main');
    const open = me.tabs.find((t) => (t.id ? `/tab/${t.id}` : '') === BASE);
    for (const p of pages(me)) {
      const a = el('a', p.on ? 'on' : '', icon(p.pic), el('span', '', p.label), p.href === '/' && open && open.todo > 0 && count(open.todo));
      a.href = at(p.href); a.title = folded ? p.label : ''; a.setAttribute('aria-label', p.label);
      if (p.href === '/layouts') a.target = '_self'; // a page of its own
      if (p.on) a.setAttribute('aria-current', 'page');
      main.append(a);
    }

    let who = null;
    if (me.kind === 'user') {
      const out = el('button', 'small', 'Sign out');
      out.addEventListener('click', async () => {
        out.disabled = true;
        try { await fetch(at('/api/logout'), { method: 'POST', headers: { 'X-Requested-With': 'intakeflow' } }); } finally { location.assign(at('/')); }
      });
      who = el('div', 'who', el('span', '', me.user), out);
    }
    const side = el('aside', '', el('div', 'railhead', brand, toggle), el('div', 'group-of', el('h2', '', 'Clients'), clients, add), main, who);
    side.id = 'side';
    document.body.prepend(side);
    side.scrollTop = scrolled;
    const now = main.querySelector('.on');
    if (now) main.scrollLeft = now.offsetLeft - main.offsetLeft - 12; // on a phone the pages are a row that scrolls
  }
  /** For pages that have no other use for the session. */
  async function load() {
    try { const s = await (await fetch(at('/api/session'))).json(); if (s.signed_in) draw(s); } catch { /* the page itself says what is wrong */ }
  }
  return { at, path, draw, load, base: BASE };
})();
