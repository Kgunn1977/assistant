// The desk's page: the shell (header, search box, section buttons), the three calls to the desk, and live updates.
// Plain JavaScript, no framework. Mail is in mail.js, texts in texts.js, search in search.js.
"use strict";

const desk = {
  async data(part, args) {
    let r;
    try { r = await fetch("/data?part=" + encodeURIComponent(part) + "&args=" + encodeURIComponent(JSON.stringify(args || {}))); }
    catch (e) { return { ok: false, why: "The assistant did not answer." }; }
    if (r.status === 401) { location.replace("/"); return null; }
    const text = await r.text();
    try { return JSON.parse(text); } catch (e) { return r.ok ? text : { ok: false, why: "The assistant gave an answer the page cannot read." }; }
  },
  async press(kind, args, secondPressId) {
    let r;
    try {
      r = await fetch("/press", { method: "POST", headers: { "Content-Type": "application/json", "X-Desk-Page": "1" },
        body: JSON.stringify({ kind, args: args || {}, press_id: crypto.randomUUID(), second_press_id: secondPressId || null }) });
    } catch (e) { return { ok: false, why: "The assistant did not answer." }; }
    if (r.status === 401) { location.replace("/"); return null; }
    try { return await r.json(); } catch (e) { return { ok: false, why: "The assistant gave an answer the page cannot read." }; }
  },
  listen(onChange) {
    const es = new EventSource("/refresh");
    let lost = false;
    es.onerror = () => { lost = true; };
    es.onopen = () => { if (lost) { lost = false; onChange({ again: true }); } };       // what came while it was away is read again
    es.onmessage = (e) => {
      let c; try { c = JSON.parse(e.data); } catch (err) { return; /* a change the page cannot read */ }
      if (c && c.page) {                                    // every open tab: the page's files changed (an update or a put-back), so load them afresh
        if (desk.pageId && desk.pageId !== c.page) { location.reload(); return; }
        desk.pageId = c.page; return;
      }
      onChange(c);
    };
    return es;
  },
};

// h("div", {class: "row", on: {click: fn}}, child, "text") builds a node; text is always set as text, never as markup.
function h(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") e.className = v;
    else if (k === "text") e.textContent = v;
    else if (k === "on") for (const [ev, fn] of Object.entries(v)) e.addEventListener(ev, fn);
    else if (k === "style") e.style.cssText = v;
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const c of kids.flat(3)) if (c != null && c !== false) e.append(c.nodeType ? c : document.createTextNode(String(c)));
  return e;
}

const D = {
  PAGE: 30,                       // messages asked for at once: never dozens in one burst (P21)
  section: "cards",
  cards: null,                    // the card page: made once, then only shown or hidden, so an open card stays as it is
  listeners: [],                  // each gets every change, one by one
  waiting: [],                    // changes the section shown has not seen yet
  // style: a look's name, as the settings keep it (its theme comes with it)
  settings: { style: "glass", card_button: true, mark_read_when_opened: false },
  sections: {},
  el: {},
  timer: null,

  // ---- small helpers
  bad(r) { return !r || r.ok === false || !!r.not_built; },
  why(r) {
    if (!r) return "The assistant did not answer.";
    if (r.not_built) return r.why || (r.not_built + " is not built yet");
    return r.why || "That did not work.";
  },
  parseFrom(s) {
    s = String(s || "");
    const m = s.match(/^\s*"?([^"<]*?)"?\s*<([^>]+)>\s*$/);
    if (m) return { name: m[1].trim() || m[2], addr: m[2] };
    return { name: s.trim(), addr: s.includes("@") ? s.trim() : "" };
  },
  initials(name) {
    const w = String(name || "?").replace(/[^\p{L}\p{N} ]/gu, " ").trim().split(/\s+/).filter(Boolean);
    return ((w[0] || "?")[0] + (w.length > 1 ? w[w.length - 1][0] : "")).toUpperCase();
  },
  color(name) {
    const pal = ["#ffc561", "#8fb0ff", "#6ee3a5", "#d7b4ff", "#ff9f8a"];
    let n = 0;
    for (const ch of String(name || "")) n = (n * 31 + ch.codePointAt(0)) >>> 0;
    return pal[n % pal.length];
  },
  avatar(name) { return h("span", { class: "av", style: "background:" + D.color(name), "aria-hidden": "true" }, D.initials(name)); },
  when(ms, long) {
    if (ms == null || ms === "") return "";
    const d = new Date(typeof ms === "number" ? ms : (isNaN(Number(ms)) ? ms : Number(ms)));
    if (isNaN(d)) return "";
    const now = new Date(), day = 86400000;
    const time = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    const sameDay = d.toDateString() === now.toDateString();
    if (long) return d.toLocaleDateString([], { weekday: "short", month: "numeric", day: "numeric" }) + ", " + time;
    if (sameDay) return time;
    if (now - d < 6 * day) return d.toLocaleDateString([], { weekday: "short" }) + " " + (d.getMonth() + 1) + "/" + d.getDate();
    return (d.getMonth() + 1) + "/" + d.getDate() + (d.getFullYear() !== now.getFullYear() ? "/" + String(d.getFullYear()).slice(2) : "");
  },
  note(text, bad) {
    if (!D.el.note) return;
    D.el.note.textContent = text || "";
    D.el.note.className = "note" + (bad ? " bad" : "");
  },
  empty(text) { return h("p", { class: "empty" }, text); },
  // row 252: code is never in the words shown. The same test as changes.code_words (CODE is its pattern, kept one by a test): a sentence that names
  // code, a command or a path, and every fenced block, goes into one collapsed "Show the code" under the plain words, closed until clicked.
  CODE: "`|\\b[A-Za-z]:\\\\|\\w[\\\\/][\\w.-]+\\.\\w{1,4}\\b|\\b\\w+\\.(?:py|pyw|js|md|json|html|css|db|txt|bat|ps1)\\b|\\.\\w+:\\d+|\\bline \\d+|\\b[a-z_]{2,}\\.(?!(?:com|org|net|io|test|gov|edu|ca|us)\\b)[a-z_]{2,}\\b|\\b[a-z]+_[a-z0-9_]+\\b|\\b\\w+\\(\\)|\\bmcp__\\w+|\\bapptools\\b",
  codeIn(text) { return new RegExp(D.CODE).test(String(text || "")); },
  fold(text, code, summary) {
    const plain = [], hid = (Array.isArray(code) ? code : code == null ? [] : [code]).map(String).filter(Boolean);
    const rows = String(text == null ? "" : text).split("\n");
    for (let i = 0; i < rows.length; i++) {
      if (/^\s*```/.test(rows[i])) {                                // a fenced block: all of it is code
        const block = [rows[i]];
        while (++i < rows.length) { block.push(rows[i]); if (/^\s*```/.test(rows[i])) break; }
        hid.push(block.join("\n"));
        continue;
      }
      const keep = [];
      for (const s of rows[i].split(/(?<=[.!?:])\s+/)) (D.codeIn(s) ? hid : keep).push(s);
      if (keep.join(" ").trim()) plain.push(keep.join(" "));
    }
    const out = [plain.join("\n")];
    if (hid.length) out.push(h("details", { class: "codefold" }, h("summary", {}, summary || "Show the code"), h("pre", { class: "src-text" }, hid.join("\n"))));
    return out;
  },
  // row 308: every document or outside link anywhere on the page opens in a tab of its own, never in place of the page
  isDocLink(a) {
    const href = a.getAttribute("href") || "";
    if (!href || href.startsWith("#") || a.hasAttribute("download")) return false;
    let u; try { u = new URL(href, location.href); } catch (x) { return false; }
    return /^(blob|data):/.test(u.protocol) || u.origin !== location.origin || /\.(pdf|docx?|xlsx?|pptx?|csv|txt|rtf|odt|ods|png|jpe?g|gif|webp|zip)$/i.test(u.pathname);
  },
  button(face, fn, cls, title) { return h("button", { type: "button", class: "btn" + (cls ? " " + cls : ""), title, on: { click: fn } }, face); },
  // row 263: a button that starts work is gone the moment it is pressed, so it cannot be pressed twice. go(e, b) does the press and gives its answer;
  // refused or failed, the button comes back with the reason beside it (o.quiet: go shows the reason itself); done, it comes back too unless o.stay.
  failed(r) { return D.bad(r) || ["done", "saved", "sent", "deleted", "removed", "closed", "undone"].some((k) => r[k] === false); },
  onceButton(face, go, o) {
    o = o || {};
    const b = D.button(face, async (e) => {
      if (b.hidden) return;
      if (b.said) { b.said.remove(); b.said = null; }
      b.hidden = true;
      let r;
      try { r = await go(e, b); } catch (err) { r = { ok: false, why: "That did not work." }; }
      if (r && r.repeat) return;                                 // pressed already, in another tab: it is being done once
      if (D.failed(r)) {
        b.hidden = false;
        if (!o.quiet) { b.said = h("span", { class: "small presswhy", role: "status" }, D.why(r)); b.after(b.said); }
      } else if (!o.stay) b.hidden = false;
    }, o.cls, o.title);
    return b;
  },
  // the frame every plain section has: its title, then what is in it
  frame(el, title, ...kids) { el.append(h("section", { class: "sec" }, h("div", { class: "sec-h" }, h("h2", {}, title)), h("div", { class: "sec-b" }, kids))); },
  // what a Card press answered, with a button to the card
  cardMade(r) {
    if (D.bad(r) || r.card == null) { D.note(D.why(r), true); return; }
    D.note("");
    D.el.note.append(r.made === false ? "It is on a card already. " : "A card is being written. ", D.button("Show the card", () => D.openCard(r.card), "sm"));
  },
  // a Card button: reads Building from the press until the assistant answers, even when the list is drawn again; other Card buttons can be pressed meanwhile
  building: new Set(),
  cardButton(key, title, args, cls) {
    const b = h("button", { type: "button", class: "btn" + (cls ? " " + cls : ""), title, "data-card-key": key }, "Card");
    const look = (on) => { b.disabled = on; b.textContent = on ? "Building" : "Card"; };
    look(D.building.has(key));
    b.addEventListener("click", async () => {
      if (D.building.has(key)) return;
      D.building.add(key);
      look(true);
      const r = await desk.press("open_card", args());
      D.building.delete(key);
      for (const x of document.querySelectorAll("button[data-card-key]")) if (x.dataset.cardKey === key) { x.disabled = false; x.textContent = "Card"; }
      D.cardMade(r);
    });
    return b;
  },
  openCard(id) { D.go("cards"); return D.cards && D.cards.open(id); },
  // why no draft was made, in el; with sending off, the button that turns it on is right there
  noDraft(el, r) {
    if (!r || r.offer !== "sending_on") { el.textContent = (r && (r.why || (D.bad(r) && D.why(r)))) || "No draft was made."; return; }
    const on = h("button", { type: "button", class: "btn", on: { click: async () => {
      on.disabled = true;
      const s = await desk.press("setting", { name: "sending_on", value: true });
      el.textContent = s && s.saved ? "Sending is on. Press the button again to make the draft." : D.why(s);
    } } }, "Turn sending on");
    el.replaceChildren("Sending is off, so no draft was made. ", on);
  },

  // ---- the shell
  async start() {
    D.build();
    const names = ["style", "card_button", "mark_read_when_opened", "setup_finished"];
    const got = await Promise.all(names.map((n) => desk.data("setting", { name: n })));
    const known = {};
    names.forEach((n, i) => { const v = got[i]; if (v !== null && v !== undefined && typeof v !== "object") D.settings[n] = known[n] = v; });      // "" and false too
    D.cards = DeskCards.mount(D.el.cardhost, { read: desk.data, press: desk.press, title: "",
      listen: (fn) => { D.listeners.push(fn); return () => { D.listeners = D.listeners.filter((x) => x !== fn); }; },
      look: known.style, onStyle: D.saveStyle,
      ruleAsk: (rule, card) => D.ruleAsk(rule, card), mailBody: (m, pictures) => D.mailBody(m, pictures),
      openText: (thread, mid) => D.openText(thread, mid),       // the Rule book's card, the Mail tab's body, a text in its conversation
      view: (v, card) => D.placeView(v, card) });               // a view a card places, drawn by its own tab (decision 183)
    D.paint();
    const setup = known.setup_finished === "";               // a desk still being set up opens on its steps
    if (setup) D.el.nav.prepend(h("button", { type: "button", class: "btn", "data-sec": "setup", on: { click: () => D.go("setup") } }, "Setup"));
    if (D.chat) D.chat.start(D.el.chat);
    if (D.additions) D.additions.start();
    desk.listen((change) => D.changed(change));
    D.work();
    const [first, card] = (location.hash || "").slice(1).split("/");
    if (first === "cards" && card) D.openCard(decodeURIComponent(card));      // from a phone alert
    else D.go(first !== "search" && D.sections[first] ? first : setup ? "setup" : "cards");
    D.keepTop();
    addEventListener("hashchange", () => { const c = location.hash.match(/^#cards\/(.+)/); if (c) D.openCard(decodeURIComponent(c[1])); });
  },
  async saveStyle(look) {
    D.paint();
    const a = await desk.press("setting", { name: "style", value: look });
    if (!(a && a.saved)) D.note("The look is changed here, but the assistant did not save it: " + D.why(a), true);
  },
  // the look's own extra colors that looks.css uses on every tab (--lk-shadow and --lk-edge are the look's --shadow and --edge)
  LOOK_VARS: ["--c1", "--c2", "--c3", "--c4", "--c1-ink", "--c3-ink", "--a-ink", "--crit", "--crit-soft", "--dk", "--shade", "--lit", "--hi", "--lo", "--glass-blur", "--glass-edge",
    "--glass-field", "--console-ink", "--frost", "--frosted", "--tonal-fg", "--glow", "--case", "--case-edge", "--case-ink", "--case-n", "--title", "--field-bg",
    "--neon", "--neon-hot", "--bay", "--clear", "--floor", "--city", "--smoke", "--today", "--cut", "--lk-shadow", "--lk-edge"],
  // The look's own colors, letters and ground, as the card page has them, put on the whole desk. Glass is assistant.css as accepted.
  paint() {
    const root = D.el.root, from = document.getElementById("deskcards"); if (!from) return;
    const cs = getComputedStyle(from), get = (n) => cs.getPropertyValue(n).trim(), set = (n, v) => root.style.setProperty(n, v);
    const look = from.getAttribute("data-look"), t = from.getAttribute("data-theme");
    const light = t === "light";          // each look has its one theme, set with the look
    root.removeAttribute("style");
    root.className = "desk" + (light ? " light" : "") + (look === "glass" ? "" : " looked");
    root.setAttribute("data-look", look); root.setAttribute("data-theme", light ? "light" : "dark");      // the look files style every tab by these
    for (const n of D.LOOK_VARS) { const v = get(n === "--lk-shadow" ? "--shadow" : n === "--lk-edge" ? "--edge" : n); if (v) set(n, v); }
    if (look !== "glass") {
      for (const [to, n] of [["--bg", "--bg"], ["--surface", "--surface"], ["--sunk", "--sunk"], ["--line", "--line"], ["--soft", "--line-soft"], ["--field-line", "--field-line"],
        ["--fg", "--fg"], ["--fg2", "--fg-2"], ["--fg3", "--fg-3"], ["--accent", "--accent"], ["--accent-fg", "--accent-fg"], ["--accent-soft", "--accent-soft"], ["--accent-line", "--accent"],
        ["--warn", "--warn"], ["--warn-soft", "--warn-soft"], ["--ok", "--ok"], ["--ok-soft", "--ok-soft"], ["--well", "--sunk"], ["--on", "--accent-soft"], ["--on-fg", "--fg"],
        ["--rec", "--fg"], ["--rec-fg", "--bg"], ["--r", "--r"], ["--r-sm", "--r-sm"], ["--r-btn", "--r-btn"], ["--f-display", "--f-display"]]) set(to, get(n));
      const ink = D.rgb(get("--fg")), ground = D.rgb(get("--bg")), panel = D.rgb(get("--surface"));
      set("--solid", panel[3] < 1 ? "color-mix(in srgb, " + get("--surface") + " 30%, " + get("--bg") + ")" : get("--surface"));
      set("--edge", "0 0 transparent"); set("--shadow", "none");
      root.style.fontFamily = cs.fontFamily;
      if (D.contrast(ink, ground) < 4.5) root.classList.add("boxed");        // words that cannot be read on the ground itself get a panel under them
      root.style.background = get("--look-field") || get("--bg");             // the look's field, once, on the desk; the Cards view paints none
      root.style.backgroundAttachment = "fixed";                               // the same field behind every tab
    }
    document.documentElement.style.background = document.body.style.background = get("--bg");
    if (D.additions) D.additions.paint();                 // an add-on's page follows the look at once
  },
  rgb(c) {
    const e = h("i", { hidden: true }); e.style.color = c; D.el.root.append(e);
    const v = getComputedStyle(e).color, n = (v.match(/[\d.]+/g) || [0, 0, 0]).map(Number); e.remove();
    return [n[0], n[1], n[2], n.length > 3 ? n[3] : 1];
  },
  contrast(a, b) {
    const l = (c) => c.slice(0, 3).map((x) => { x /= 255; return x <= .03928 ? x / 12.92 : Math.pow((x + .055) / 1.055, 2.4); }).reduce((s, x, i) => s + x * [.2126, .7152, .0722][i], 0);
    const x = l(a), y = l(b);
    return (Math.max(x, y) + .05) / (Math.min(x, y) + .05);
  },
  build() {
    D.el.root = document.getElementById("root");
    const page = document.getElementById("page");
    D.el.clock = h("span", { class: "small" });
    D.el.q = h("input", { type: "search", placeholder: "Search all mail and texts" });
    D.el.note = h("p", { class: "note", role: "status", "aria-live": "polite" });
    D.el.work = h("div", { class: "glass workbar", role: "status", "aria-live": "polite", hidden: true });   // what the first run is doing now, on every tab
    D.el.main = h("div", { class: "col secmain", style: "gap:20px" });
    D.el.cardhost = h("div", { class: "cardhost" });
    D.el.today = h("aside", { class: "glass today" });
    D.el.cards = h("div", { class: "cardcols", hidden: true }, D.el.cardhost, D.el.today);
    D.el.chat = h("section", { class: "glass col", "aria-label": "Talk to your assistant" });
    D.el.nav = h("nav", { class: "row", "aria-label": "Sections" });
    D.el.ptitle = h("h2", { class: "ptitle", "aria-live": "polite" });          // a phone: only the section's name at the top; swipe for the next one
    const form = h("form", { class: "find", style: "flex:1 1 260px", on: { submit: (e) => { e.preventDefault(); D.search(D.el.q.value); } } },
      h("label", {}, h("span", { class: "vh" }, "Search"), D.el.q));
    D.el.find = form;
    D.el.out = h("button", { type: "button", class: "btn out", on: { click: D.signOut } }, "Sign out");
    D.el.head = h("header", { class: "row deskhead", style: "gap:12px" }, h("h1", {}, "Your assistant"), D.el.out, D.el.clock);
    D.el.bar = h("div", { class: "deskbar" }, D.el.nav);            // a wide screen: search and the section buttons, always in view
    page.append(D.el.ptitle, D.el.head, D.el.chat, D.el.bar, D.el.work, D.el.note, D.el.cards, D.el.main);
    D.place();
    if (window.matchMedia) matchMedia("(max-width:600px)").addEventListener("change", D.place);
    D.swipe();
    for (const [id, title] of D.order) {
      D.el.nav.append(h("button", { type: "button", class: "btn", "data-sec": id, on: { click: () => D.go(id) } }, title));
    }
    const tick = () => { D.el.clock.textContent = D.when(Date.now(), true); };
    tick();
    setInterval(tick, 30000);
  },
  order: [["cards", "Cards"], ["mail", "Mail"], ["texts", "Texts"], ["calendar", "Calendar"], ["hidden", "Hidden"], ["contacts", "Contacts"],
    ["settings", "Settings"]],                    // the Rule book is a section of Settings (decision 106)
  wide() { return innerWidth > 600; },
  // the search box: above the section buttons on a wide screen, beside Sign out on a phone
  place() {
    if (D.wide()) D.el.bar.prepend(D.el.find); else D.el.head.insertBefore(D.el.find, D.el.out);
  },
  // the top of a section: the chat scrolled up out of view, under the search and the buttons (a phone: under the section's name)
  top() {
    const under = D.wide() ? 20 : 14 - D.el.ptitle.offsetHeight;
    window.scrollTo(0, D.el.chat.getBoundingClientRect().bottom + window.scrollY + under);
  },
  // until he scrolls or types, the page keeps the chat out of view while it fills in
  keepTop() {
    let auto = true;
    for (const ev of ["wheel", "touchstart", "keydown", "mousedown"]) addEventListener(ev, () => { auto = false; }, { once: true, passive: true });
    if (window.ResizeObserver) new ResizeObserver(() => { if (auto) D.top(); }).observe(D.el.chat);
  },
  // a phone: a sideways swipe goes to the next or the earlier section, in the order of the section buttons
  swipe() {
    // (each one lands on the section's top, the chat scrolled up out of view)
    let x = 0, y = 0, on = false;
    addEventListener("touchstart", (e) => {
      const t = e.touches[0];
      on = e.touches.length === 1 && innerWidth <= 600 && !e.target.closest("input,textarea,select,iframe,.reader");
      x = t.clientX; y = t.clientY;
    }, { passive: true });
    addEventListener("touchend", (e) => {
      if (!on) return;
      const t = e.changedTouches[0], dx = t.clientX - x, dy = t.clientY - y;
      if (Math.abs(dx) < 60 || Math.abs(dx) < 1.5 * Math.abs(dy)) return;
      const ids = [...D.el.nav.children].map((b) => b.getAttribute("data-sec")), i = ids.indexOf(D.section);
      const next = ids[(i + (dx < 0 ? 1 : -1) + ids.length) % ids.length];
      D.go(next);
    }, { passive: true });
  },
  async signOut(everywhere) {
    let ok = false;
    try { ok = (await fetch("/sign_out", { method: "POST", headers: { "Content-Type": "application/json", "X-Desk-Page": "1" }, body: JSON.stringify({ everywhere: everywhere === true }) })).ok; } catch (e) { /* said below */ }
    if (ok) location.replace("/"); else D.note("Not signed out: the assistant did not answer.", true);
  },
  signOutAll() { D.signOut(true); },
  go(id) {
    D.section = id;
    try { history.replaceState(null, "", "#" + id); } catch (e) { /* not important */ }
    for (const b of D.el.nav.children) {
      b.classList.toggle("on", b.getAttribute("data-sec") === id);
      if (b.getAttribute("data-sec") === id) D.el.ptitle.textContent = b.textContent;
    }
    D.note("");
    D.el.main.replaceChildren();
    D.el.cards.hidden = id !== "cards";
    if (D.additions && D.additions.shown) D.additions.shown(id);      // each add-on's frame stays on the page, shown only in its own section (row 272)
    const s = D.sections[id];
    if (s) s.show(D.el.main);
    D.top();
  },

  // ---- live updates: a change never replaces what is being read; each section updates in place. The card page and the chat get each change at
  // once; the section shown gets all that came in the last moment, as a list, so it reads the desk once.
  // the bar at the top while the first run works: the stage's words and the weeks done; it goes when the stage is done
  async work() {
    const r = await desk.data("setup", {}), words = r && !D.bad(r) && typeof r.waiting === "string" ? r.waiting : "";
    if (!D.el.work) return;
    D.el.work.textContent = words;
    D.el.work.hidden = !words;
  },
  changed(change) {
    change = change || {};
    if (change.setup || change.again) D.work();
    for (const fn of D.listeners) { try { fn(change); } catch (e) { console.error(e); } }
    if (Object.keys(change).every((k) => k === "chat" || k === "banner")) return;
    D.waiting.push(change);
    if (D.timer) return;
    D.timer = setTimeout(() => {
      D.timer = null;
      const all = D.waiting, s = D.sections[D.section]; D.waiting = [];
      if (s && s.changed) s.changed(all);
    }, 700);
  },
};
D.sections.cards = {                         // the card page itself is always there, see D.cards; with it comes the Today panel
  show() { if (D.today) D.today(D.el.today); },
  changed(all) { if (D.today && all.some((c) => c.line || c.again || c.mail_link)) D.today(D.el.today); },      // mail_link: the mail add-on is linked again
};
// decision 183: a view a card places, drawn by the tab it belongs to, filled with the card's items. Anything in it that acts is that tab's own press or
// Send, as on its own page.
D.placeView = (v, card) => {
  const box = h("div", { class: "col" });
  const draw = {
    rule: () => (v.rule_data && D.placeRule ? D.placeRule(v.rule_data, card) : D.empty("That rule is not in the Rule book now.")),
    thread: () => (D.textThread ? D.textThread(box, v.conversation) : null),
    contact: () => (D.contactFind ? D.contactFind(box, v.name) : null),
    day: () => (D.calendarSpan ? D.calendarSpan(box, v.date, 1) : null),
    week: () => (D.calendarSpan ? D.calendarSpan(box, v.date, 7) : null),
    addon: () => (D.additions && D.additions.place ? D.additions.place(v.addon, v.item) : null),
    updates: () => (D.updatesView ? D.updatesView(box) : null),
  }[v.kind];
  if (!draw) return null;
  const n = draw();
  return n && n.nodeType ? n : box;
};
// row 308: a press on a document or outside link anywhere on the page (cards, mail, texts, chat, Settings) opens it in a tab of its own
if (typeof document !== "undefined" && document.addEventListener) document.addEventListener("click", (e) => {
  const a = e.target && e.target.closest ? e.target.closest("a[href]") : null;
  if (a && D.isDocLink(a)) { a.target = "_blank"; a.rel = "noopener noreferrer"; }
}, true);
