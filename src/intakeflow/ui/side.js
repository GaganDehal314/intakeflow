// The sidebar with one tab per client (tabs.py), and the addresses inside a tab: /tab/<id>/... instead of /...
'use strict';
const Side = (() => {
  const BASE = (/^\/tab\/[a-z0-9-]+(?=\/|$)/.exec(location.pathname) || [''])[0];
  /** An address of this app as it is called inside the open tab. Calling it twice changes nothing. */
  const at = (path) => (!BASE || !path.startsWith('/') || /^\/(tab|ui|auth)\//.test(path) ? path : BASE + path);
  const path = () => location.pathname.slice(BASE.length) || '/';
  const el = (tag, cls, ...kids) => { const e = document.createElement(tag); if (cls) e.className = cls; e.append(...kids); return e; };
  const KEY = 'intakeflow.side';
  let hidden = false;
  try { hidden = localStorage.getItem(KEY) === 'hidden'; } catch { /* storage is off: the sidebar is shown */ }

  /** `onAdd`: opens the dialog for a new tab; only for administrators. Without tabs and without that right there is no sidebar. */
  function draw(tabs, onAdd) {
    const old = document.getElementById('side');
    if (old) old.remove();
    const on = (tabs || []).length > 1 || !!onAdd;
    document.body.classList.toggle('with-side', on);
    document.body.classList.toggle('side-hidden', on && hidden);
    if (!on) return;
    const toggle = el('button', 'plain toggle', hidden ? '»' : 'Hide');
    toggle.setAttribute('aria-expanded', String(!hidden));
    toggle.setAttribute('aria-label', hidden ? 'Show the sidebar' : 'Hide the sidebar');
    toggle.addEventListener('click', () => { hidden = !hidden; try { localStorage.setItem(KEY, hidden ? 'hidden' : 'shown'); } catch { /* not remembered */ } draw(tabs, onAdd); document.querySelector('#side .toggle').focus(); });
    const nav = el('nav', '');
    nav.setAttribute('aria-label', 'Tabs');
    for (const t of tabs) {
      const here = (t.id ? `/tab/${t.id}` : '') === BASE;
      const a = el('a', here ? 'on' : '', el('span', '', t.name));
      a.href = t.id ? `/tab/${t.id}/` : '/';
      a.target = '_self'; // another tab is another workspace: the page is loaded afresh
      if (here) a.setAttribute('aria-current', 'true');
      if (t.todo) { const n = el('small', '', String(t.todo)); n.title = `${t.todo} to do`; a.append(n); }
      nav.append(a);
    }
    const side = el('aside', '', toggle, nav);
    side.id = 'side';
    if (onAdd) { const b = el('button', 'plain add', '+ Add a tab'); b.addEventListener('click', onAdd); side.append(b); }
    document.body.prepend(side);
  }
  async function load() {
    try { const s = await (await fetch(at('/api/session'))).json(); if (s.signed_in) draw(s.tabs); } catch { /* the page itself says what is wrong */ }
  }
  return { at, path, draw, load, base: BASE };
})();
