"use strict";
/* The parts page. Text from documents and records only ever goes through textContent. */
const $ = (s, el = document) => el.querySelector(s);
const main = $("#main");
const h = (tag, props = {}, ...kids) => {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else if (k in el && k !== "list") el[k] = v;
    else el.setAttribute(k, v);
  }
  for (const c of kids.flat(3)) if (c !== null && c !== undefined && c !== false) el.append(c.nodeType ? c : String(c));
  return el;
};
const fill = (el, ...kids) => el.replaceChildren(...kids.flat(3).filter((c) => c !== null && c !== undefined && c !== false));
const many = (v, word) => `${n(v)} ${word}${v === 1 ? "" : "s"}`;
const day = (v) => { const d = new Date(v + "T00:00:00"); return isNaN(d) ? v : d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" }); };
let toastTimer;
function toast(text) {
  const t = $("#toast");
  t.textContent = text; t.hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { t.hidden = true; }, 6000);
}
async function api(path, body) {
  const r = await fetch(path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json", "X-Requested-With": "intakeflow" }, body: JSON.stringify(body) });
  if (r.status === 401) { location.href = "/"; throw new Error("Please sign in"); }
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "That did not work");
  return d;
}
const busy = (btn, fn) => async () => {
  btn.disabled = true;
  try { await fn(); } catch (e) { toast(e.message); } finally { btn.disabled = false; }
};
const button = (text, fn, cls = "small") => { const b = h("button", { type: "button", class: cls }, text); b.addEventListener("click", busy(b, fn)); return b; };

const TABS = [["requests", "Requests"], ["instructions", "Instructions"], ["families", "Part families"], ["records", "Records check"]];
const KIND = { quote_request: "Quote request", purchase_order: "Order", supplier_quote: "Supplier quote" };
const STATE = { sure: ["Matched", "ok"], confirm: ["Please confirm", "warning"], ask: ["Question open", "error"], none: ["Not in your records", "error"] };
const money = (v) => v === null || v === undefined ? "" : "$" + Number(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 4 });
const n = (v) => v === null || v === undefined ? "" : Number(v).toLocaleString("en-US");
let shown = { only: true, limit: 100 };

function route() {
  const [tab = "requests", id] = location.hash.slice(1).split("/");
  const t = TABS.some((x) => x[0] === tab) ? tab : "requests";
  $("#nav").replaceChildren(...TABS.map(([k, label]) => h("a", { href: "#" + k, class: k === t ? "on" : "", "aria-current": k === t ? "page" : null }, label)));
  ({ requests, instructions, families, records })[t](id).catch((e) => fill(main, h("p", { class: "note err" }, e.message)));
}
addEventListener("hashchange", () => { shown = { only: true, limit: 100 }; route(); });

/* ---------------------------------------------------------------- requests */

async function requests(id) {
  const { items } = await api("/api/parts/documents");
  if (!items.length) {
    fill(main, h("div", { class: "card empty" }, h("b", {}, "No requests yet"), "Send a document to the inbox, or upload one under All documents."));
    return;
  }
  const cur = id && items.some((d) => d.id === id) ? id : items[0].id;
  const pane = h("section", {}, h("p", { class: "loading" }, "Loading"));
  fill(main, h("div", { class: "desk" }, h("nav", { class: "queue", "aria-label": "Documents" }, items.map((d) => queueItem(d, d.id === cur))), pane));
  show(pane, await api("/api/parts/documents/" + cur));
}
function queueItem(d, on) {
  const total = d.lines || 1;
  return h("button", { type: "button", class: on ? "on" : "", onclick: () => { location.hash = "requests/" + d.id; } },
    h("b", {}, d.party || "Unknown sender"),
    h("span", { class: "kind" }, `${KIND[d.type] || d.type} ${d.number || ""} · ${many(d.lines, "line")}${d.status === "exported" ? " · sent" : ""}`),
    h("span", { class: "bar", "aria-hidden": "true" }, ["sure", "confirm", "ask", "none"].map((k) => { const i = h("i", { class: k }); i.style.width = 100 * (d.counts[k] || 0) / total + "%"; return i; })));
}
function show(pane, d) {
  const open = d.open_lines.filter((x) => x.match !== "sure" || x.flags.length);
  const list = shown.only && open.length ? open : d.open_lines;
  const refresh = (nd) => {
    const mark = $(".queue button.on"), counts = {};
    for (const x of nd.open_lines) counts[x.match] = (counts[x.match] || 0) + 1;
    if (mark) mark.replaceWith(queueItem({ ...nd, counts }, true));
    show(pane, nd);
  };
  const release = button(open.length || d.flags.length ? "Release anyway" : "Release", async () => {
    if (release.dataset.sure !== "1" && (open.length || d.flags.length)) { release.dataset.sure = "1"; release.textContent = `Release with ${open.length} open line${open.length === 1 ? "" : "s"}`; return; }
    await api(`/api/jobs/${d.id}/approve`, { accept_errors: true, version: d.version });
    toast("Released"); await requests(d.id);
  }, open.length || d.flags.length ? "" : "primary");
  fill(pane,
    h("div", { class: "head" },
      h("div", {}, h("h1", {}, d.party || "Unknown sender"), h("p", { class: "mut" }, `${KIND[d.type] || d.type} ${d.number || ""} · ${many(d.lines, "line")}` + (d.total ? ` · ${money(d.total)}${open.some((x) => !x.item) ? " so far" : ""}` : ""))),
      h("div", { class: "row" }, h("a", { class: "btn", href: "/jobs/" + d.id }, "Original"), d.status === "needs_review" ? release : h("span", { class: "chip ok" }, d.status === "exported" ? "Sent" : d.status))),
    ...d.flags.map((f) => h("p", { class: "note" + (f.severity === "error" ? " err" : "") }, f.message)),
    d.questions.length ? questions(d) : null,
    h("div", { class: "tabs" }, [[true, `To look at (${open.length})`], [false, `All lines (${d.open_lines.length})`]].map(([v, t]) => h("button", { type: "button", class: shown.only === v ? "on" : "", onclick: () => { shown.only = v; refresh(d); } }, t))),
    h("div", { class: "lines" }, list.slice(0, shown.limit).map((x) => line(d, x, refresh))),
    list.length > shown.limit ? h("p", { class: "row card-foot" }, h("button", { type: "button", onclick: () => { shown.limit += 200; refresh(d); } }, `Show more (${list.length - shown.limit} left)`)) : null);
}
function questions(d) {
  const text = "Hello,\n\nthank you for your request" + (d.number ? " " + d.number : "") + ". To quote the right parts we need to know:\n\n" + d.questions.map((q) => `Line ${q.line} (${q.text}): ${q.question}`).join("\n") + "\n\nThank you.";
  const area = h("textarea", { value: text, rows: Math.min(14, 7 + d.questions.length) });
  return h("details", { class: "card pad" }, h("summary", {}, `Reply to the customer with ${d.questions.length} question${d.questions.length === 1 ? "" : "s"}`), area,
    h("p", { class: "row" }, button("Copy text", async () => { await navigator.clipboard.writeText(area.value); toast("Copied"); })));
}
function facts(u) {
  if (!u) return null;
  return h("div", { class: "facts" }, u.family ? h("span", { class: "fact" }, u.family) : h("span", { class: "fact unread" }, "product not recognised"),
    u.facts.filter((f) => f.value !== null).map((f) => h("span", { class: "fact" + (f.assumed ? " assumed" : ""), title: f.assumed ? "Not written; taken from a standard or an instruction" : "" }, h("span", {}, f.label + " "), f.value)),
    u.unread.map((w) => h("span", { class: "fact unread", title: "Not understood" }, "? " + w)));
}
function line(d, x, refresh) {
  const [label, chip] = STATE[x.match] || STATE.none, r = x.result, editable = d.status === "needs_review";
  const teach = h("div", { class: "teach", hidden: true });
  const choose = (num) => async () => {
    const before = x.item && x.item.item_number;
    const nd = await api(`/api/parts/documents/${d.id}/lines/${x.n}/choose`, { item_number: num, version: d.version });
    refresh(nd);
    toast(`Line ${x.n + 1} is ${num}`);
    if (before !== num) { const el = document.querySelector(`[data-line="${x.n}"]`); if (el && el.openTeach) el.openTeach(num); }
  };
  const table = (rows) => h("table", { class: "items" }, h("thead", {}, h("tr", {}, ["Item", "Description", "What differs", "In stock", ""].map((t, i) => h("th", { class: i === 3 ? "hide num" : "" }, t)))),
    h("tbody", {}, rows.map((o) => { const cur = x.item && o.item_number === x.item.item_number; return h("tr", { class: cur ? "chosen" : "" }, h("td", { class: "no" }, o.item_number), h("td", {}, o.description, o.brand ? h("small", {}, " " + o.brand) : null), h("td", { class: "diff" }, o.differs || ""), h("td", { class: "hide num" }, n(o.available)),
      h("td", {}, editable && !(cur && x.match === "sure") ? button(cur ? "Confirm" : "Use this", choose(o.item_number)) : null)); })));
  const found = h("div", {});
  const search = h("input", { type: "search", placeholder: "Find another item by number, size or words", "aria-label": "Find another item" });
  let timer;
  search.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(async () => { try { const { items } = await api("/api/parts/items?q=" + encodeURIComponent(search.value)); found.replaceChildren(items.length ? table(items) : ""); } catch (e) { toast(e.message); } }, 250); });
  const openTeach = async (item) => {
    teach.hidden = false;
    let s = null;
    if (item) try { s = (await api(`/api/parts/documents/${d.id}/lines/${x.n}/suggest?item=${encodeURIComponent(item)}`)).suggestion; } catch { /* a suggestion is only a help */ }
    teachBox(teach, d, x, item || (x.item && x.item.item_number) || "", s);
  };
  const el = h("article", { class: "card line " + x.match, "data-line": x.n },
    h("div", { class: "lh" }, h("span", { class: "mut" }, "Line " + (x.n + 1)), h("span", { class: "chip " + chip }, label), h("span", { class: "qty" }, `${n(x.said.quantity)} ${x.said.uom || ""}`)),
    h("p", { class: "wrote" }, x.text), facts(x.understood),
    x.item ? h("p", { class: "why" }, h("b", {}, x.item.item_number + " "), x.item.description, h("span", { class: "mut" }, x.reason ? " · " + x.reason : "")) : h("p", { class: "why mut" }, x.reason),
    r.question ? h("p", { class: "question" }, "Ask the customer: ", r.question) : null,
    h("ul", { class: "minor" }, x.flags.filter((f) => !f.code.startsWith("item_")).map((f) => h("li", { class: f.severity }, f.message.replace(/^Line \d+: /, "")))),
    x.item ? result(d, r) : null,
    x.options.length && (x.match !== "sure" || x.options.length > 1) ? table(x.options) : null,
    editable ? h("details", { class: "more" }, h("summary", { class: "mut" }, "Another item, or teach the system"), h("div", { class: "row" }, search), found, h("p", { class: "row" }, button("Write an instruction", () => openTeach("")))) : null, teach);
  el.openTeach = openTeach;
  return el;
}
function result(d, r) {
  const parts = [["Quantity", r.base_quantity === null || r.base_quantity === undefined ? null : `${n(r.base_quantity)} ${r.base_unit}${r.quantity_note ? ` (${r.quantity_note})` : ""}`]];
  if (d.type === "supplier_quote") parts.push(["New cost", money(r.new_cost)], ["Before", money(r.old_cost)], ["Change", r.cost_change_pct === undefined ? "" : r.cost_change_pct + "%"]);
  else parts.push(["Price each", money(r.unit_price)], ["Line total", money(r.line_total)], ["Margin", r.margin_pct === undefined ? "" : r.margin_pct + "%"], ["From", r.pick_text], ["Back order", r.short ? n(r.short) : ""], ["Ready", r.ready && day(r.ready)]);
  return h("div", { class: "result" }, parts.filter((p) => p[1]).map(([k, v]) => h("span", {}, k + " ", h("b", {}, v))));
}
function teachBox(box, d, x, item, suggestion) {
  const text = h("textarea", { placeholder: 'For example: "GOLDPLATE" is what this customer calls yellow zinc.', value: suggestion ? suggestion.text : "", "aria-label": "Instruction" });
  const one = h("input", { type: "checkbox" });
  const out = h("div", {});
  const check = button("Check this instruction", async () => {
    const same = suggestion && text.value.trim() === suggestion.text;
    const i = await api("/api/parts/instructions", { job_id: d.id, line: x.n, text: text.value, item, one_customer: one.checked, effects: same ? suggestion.effects : null });
    out.replaceChildren(trial(i));
  }, "primary");
  box.replaceChildren(h("h3", {}, "How should such a line be read in future?"), h("p", { class: "mut" }, item ? `So that "${x.text}" leads to ${item}. Write it as you would tell a new colleague.` : "Write it as you would tell a new colleague."), text,
    h("label", { class: "check" }, one, `Only for ${d.party || "this customer"}`), h("p", { class: "row" }, check, button("Not now", async () => { box.hidden = true; }, "plain")), out);
}
function trial(i) {
  const r = i.report, ok = r.ok;
  const lines = [];
  if (r.example) lines.push(r.example.right ? "The line now leads to the right item by itself." : r.example.wrong ? `The line would go to ${r.example.item}, not the item you chose.` : `The line still needs a person: ${r.example.reason}.`);
  lines.push(r.checked ? (r.breaks.length ? `${r.breaks.length} of ${r.checked} confirmed matches would turn into another item:` : `None of the ${r.checked} confirmed matches changes to another item.`) : "No confirmed matches to compare with yet.");
  if (r.solved) lines.push(`${r.solved} earlier line${r.solved === 1 ? "" : "s"} would no longer need a person.`);
  if (r.now_asked) lines.push(`${r.now_asked} earlier line${r.now_asked === 1 ? "" : "s"} would need a person again.`);
  if (r.problem) lines.push(r.problem + " It is given to the model as advice.");
  return h("div", { class: "trial " + (ok ? "good" : "bad") }, h("b", {}, i.understood || "Understood"), h("ul", {}, i.effects_text.map((t) => h("li", {}, t))), lines.map((t) => h("p", {}, t)), h("ul", {}, r.breaks.map((b) => h("li", {}, `${b.text}: ${b.item} would become ${b.would_be}`))),
    ok ? h("p", { class: "row" }, button("Switch it on", async () => { const s = await api(`/api/parts/instructions/${i.id}/switch`, { on: true }); toast(`In force. ${s.documents_changed} waiting document${s.documents_changed === 1 ? "" : "s"} changed.`); route(); }, "primary")) : h("p", {}, "It cannot be switched on like this. Word it more narrowly, or keep it to this customer."));
}

/* ---------------------------------------------------------------- instructions, families, records */

async function instructions() {
  const { items, confirmed } = await api("/api/parts/instructions");
  fill(main, h("div", { class: "head" }, h("div", {}, h("h1", {}, "Instructions from reviewers"), h("p", { class: "mut" }, `Each one was tried on every match people had confirmed. ${n(confirmed)} so far.`))),
    items.length ? h("div", { class: "stack" }, items.map((i) => h("article", { class: "card pad" + (i.status === "active" ? "" : " off") },
      h("div", { class: "lh row" }, h("b", {}, i.text), h("span", { class: "chip" + (i.status === "active" ? " ok" : "") }, i.status === "active" ? "In force" : "Off")),
      h("p", { class: "mut" }, `${i.family_title}${i.customer ? " · only " + i.customer_name : ""} · ${i.by} · ${new Date(i.created_at).toLocaleDateString()}`),
      h("ul", {}, i.effects_text.map((t) => h("li", {}, t))), i.line ? h("p", { class: "mut" }, `From the line "${i.line}"${i.item ? ", which is " + i.item : ""}`) : null,
      h("p", { class: "row" }, button(i.status === "active" ? "Switch off" : "Switch on", async () => { await api(`/api/parts/instructions/${i.id}/switch`, { on: i.status !== "active" }); await instructions(); })))))
      : h("div", { class: "card empty" }, h("b", {}, "None yet"), "When a line is matched wrong, choose the right item and write how such a line should be read."));
}
async function families() {
  const { items } = await api("/api/parts/families");
  fill(main, h("div", { class: "head" }, h("div", {}, h("h1", {}, "Part families"), h("p", { class: "mut" }, "What the system knows about each kind of part. A line is only matched by itself when all of its characteristics agree."))),
    h("div", { class: "stack" }, items.sort((a, b) => b.count - a.count).map((f) => h("details", { class: "card family" }, h("summary", {}, h("b", {}, f.title), h("span", { class: "mut" }, ` · ${many(f.count, "item")}`)), h("pre", {}, f.instructions),
      h("p", {}, h("b", {}, "Characteristics: "), f.facts.map((x) => x.label).join(", ")), f.notes.length ? h("div", {}, h("b", {}, "From your reviewers"), h("ul", {}, f.notes.map((t) => h("li", {}, t)))) : null))));
}
async function records() {
  const d = await api("/api/parts/health");
  const list = (title, note, rows, count) => rows.length ? h("details", { class: "card family" }, h("summary", {}, h("b", {}, title), h("span", { class: "mut" }, ` · ${n(count)}`)), h("p", { class: "mut" }, note), h("div", { class: "tablewrap" }, h("table", {}, h("tbody", {}, rows)))) : null;
  const row = (i) => h("tr", {}, h("td", {}, i.item_number), h("td", {}, i.description), h("td", { class: "diff" }, i.unread));
  fill(main, h("div", { class: "head" }, h("div", {}, h("h1", {}, "Records check"), h("p", { class: "mut" }, "What in your item records gets in the way of matching."))),
    h("div", { class: "kpis" }, [["Items", d.items], ["Entered twice", d.doubles_count], ["Not fully understood", d.partly_count], ["Without a family", d.no_family_count]].map(([k, v]) => h("div", { class: "card" }, h("b", {}, n(v)), k))),
    h("div", { class: "stack" },
      list("Entered twice", "The same part under two numbers. Every request for it has to be decided by a person.", d.doubles.map((g) => h("tr", {}, h("td", {}, g.map((i) => h("div", {}, `${i.item_number}  ${i.description}`))))), d.doubles_count),
      list("Not fully understood", "The last column shows the words that were not understood. An instruction or a family file can explain them.", d.partly_read.map(row), d.partly_count),
      list("Without a family", "These are only matched by number or by exactly the same wording.", d.no_family.map(row), d.no_family_count),
      d.unread_words.length ? h("div", { class: "card family" }, h("b", {}, "Words not understood, most frequent first"), h("p", { class: "words" }, d.unread_words.map(([w, c]) => h("span", { class: "chip" }, `${w} ${c}`)))) : null));
}
route();
