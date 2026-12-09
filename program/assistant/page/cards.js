// The card page: the list of cards and the open card, copied from the approved page (New desk cards.html, 12/2).
// Hook-up: DeskCards.mount(element, {read, press, listen})
//   read(part, args)   gives a promise of data, the same parts and answers as desk.data
//   press(kind, args)  gives a promise of the answer, the same kinds and answers as desk.press
//   listen(fn)         calls fn(change) for every live change; a change only makes the page read again
// Also: title (the top line's words, "" for none), look (to start with; its theme comes with it), onStyle(look) when the user picks another, openText(thread, message_id) to show a text in its conversation.
// Gives {open(card id), place(card id, host), under(card id), refresh(), stop()}. Every word from mail, people or a card is put in as text, never as markup.
"use strict";
var DeskCards = (function () {
  const LOOKS = ["glass", "broadsheet", "retro", "starship", "greenscreen"];
  const THEME = { glass: "dark", broadsheet: "light", retro: "light", starship: "dark", greenscreen: "dark" };      // each look has its one theme (decision 232)
  const DAY = 86400000;
  const SHOWABLE = /^(image\/(png|jpe?g|gif|webp)|application\/pdf|text\/plain)$/i;
  const EDITABLE = ["email", "reply", "reply_all", "forward", "invite_answer", "text"];
  const LATE = 3000;         // after an answer that never came, only a reading begun this long after it says what happened
  const FILTERS = [["all", "All"], ["needs", "Needs you"], ["others", "Waiting on others"], ["waiting", "Waiting"], ["someday", "Someday"], ["done", "Done"]];
  // decision 177: Newest first and Oldest first are by the card's date alone; "Waiting longest" was Oldest first, so it is gone
  const SORTS = [["newest", "Newest first"], ["oldest", "Oldest first"], ["importance", "Importance"], ["due", "Due date"], ["source", "Source"]];
  const OLD_SORT = { date: "newest", longest: "oldest" };             // a choice saved before

  // standard buttons: the same words on every card. [the answer, what the card becomes]
  const STD = {
    got: ["This card is closed. The email stays where it is, and nothing is sent.", "Done."],
    unsub: ["You are unsubscribed from this sender's list: the request has gone out.", "Done."],
    remind: ["This card leaves the list and comes back tomorrow, or on a day you pick.", "Waiting on the reminder."],
    wait: ["This card waits, and comes back when a reply arrives, or after 2 working days if none has.", "Waiting on a reply."],
    draft: ["Here is a draft reply. Nothing goes until you press Send.", "To do until you send it."],
    cal: ["This puts an event on your calendar after you check its details.", "Done."],
    rule: ["This makes a rule for mail like this and shows it to you before saving.", "Waiting for you to save the rule."],
  };
  // Every word a card shows fits its channel (decision 194, widened under the owner's rule "Fix principles first"). STD above is an email card's;
  // kindOf names the card's channel and WORDS holds what changes with it, so no line of a text card or an add-on's message card speaks of mail.
  const WORDS = {
    email: { one: "email", many: "mail", by: "Email address", where: "in your mailbox", title: "(no subject)", moved: "at the mail service" },
    text: { one: "text", many: "texts", by: "This number", where: "in your texts", title: "(no title)", moved: "where it came from" },
    other: { one: "message", many: "messages", by: "This sender", where: "where it came", title: "(no title)", moved: "where it came from" },
    none: { one: "message", many: "cards", by: "This sender", where: "where it came", title: "(no title)", moved: "where it came from" },
  };
  // A draft is drawn by its own kind's words, whatever card it sits on (decision 194, under the owner's rule "Fix principles first"): one row for every
  // kind the gate can make (gate.py KINDS), and a kind not listed gets the neutral row, never another channel's. head: the window's heading;
  // one: what is sent; lines: which lines show what Send would send.
  const DRAFT = {
    email: { head: "Email to ", one: "email", lines: "email" }, reply: { head: "Reply to ", one: "email", lines: "email" },
    reply_all: { head: "Reply to all, to ", one: "email", lines: "email" }, forward: { head: "Forward to ", one: "email", lines: "email" },
    invite_answer: { head: "Invite answer to ", one: "email", lines: "email" }, unsubscribe: { head: "Unsubscribe email to ", one: "email", lines: "email" }, text: { head: "Text to ", one: "text", lines: "text" },
    addition: { head: "Message to ", one: "message", lines: "plain" }, event: { head: "Invite to ", one: "invite", lines: "event" },
  };
  const draftWords = (k) => (Object.prototype.hasOwnProperty.call(DRAFT, k) ? DRAFT[k] : { head: "Message to ", one: "message", lines: "plain" });
  const kindOf = (c) => { const a = (c || {}).about, ch = a ? str(a.channel) : null; return ch === null ? "none" : !ch || ch === "email" || ch === "mail" ? "email" : ch === "text" ? "text" : "other"; };
  function stdSay(k, c) {                                // a standard button's [answer, what the card becomes] on this card
    const w = STD[k] || ["", ""], n = kindOf(c);
    if (n === "email" || !STD[k]) return w;
    if (k === "got") return ["This card is closed. Nothing is sent.", w[1]];
    if (k === "rule") return ["This makes a rule for " + WORDS[n].many + " like this and shows it to you before saving.", w[1]];
    return w;
  }

  // ------------------------------------------------------------------------------------------------ small helpers
  function el(tag, attrs) {
    const e = document.createElement(tag), kids = Array.prototype.slice.call(arguments, 2);
    Object.keys(attrs || {}).forEach((k) => {
      const v = attrs[k];
      if (v == null || v === false) return;
      if (k === "class") e.className = v;
      else if (k === "on") Object.keys(v).forEach((n) => e.addEventListener(n, v[n]));
      else e.setAttribute(k, v === true ? "" : v);
    });
    kids.flat(3).forEach((c) => { if (c != null && c !== false) e.append(c.nodeType ? c : document.createTextNode(String(c))); });
    return e;
  }
  const list = (x) => (Array.isArray(x) ? x : x == null ? [] : [x]);
  const str = (x) => (x == null ? "" : String(x));
  const bad = (r) => !r || r.ok === false || !!r.not_built;
  const why = (r) => (r && r.why) || (r && r.not_built ? r.not_built + " is not built yet." : "") || (r ? "That did not work." : "The assistant did not answer.");
  // the answer to a press never came: the desk may have done it. assistant.js gives these two sentences for it; the desk itself never does.
  const isLost = (r) => r == null || (r.ok === false && /^The (?:desk|assistant) (did not answer|gave an answer the page cannot read)\.$/.test(str(r.why)));
  const unsure = (r, done, not) => (isLost(r) ? "Not known whether " + done + ". The assistant did not answer." : (not || "") + why(r));
  const BACK = "The assistant answers again. The card shows what it did.";
  const no = (r) => el("span", { class: "bad" }, typeof r === "string" ? r : unsure(r, "that was done"));
  function toDate(v) {
    if (v == null || v === "") return null;
    if (/^\d{4}-\d\d-\d\d$/.test(v)) v += "T12:00";
    const d = new Date(typeof v === "string" && /^\d+$/.test(v) ? Number(v) : v);
    return isNaN(d) ? null : d;
  }
  const two = (n) => (n < 10 ? "0" : "") + n;
  const dayOf = (d) => d.getFullYear() + "-" + two(d.getMonth() + 1) + "-" + two(d.getDate());
  function age(w) {
    const t = toDate(w); if (!t) return ""; t.setHours(12, 0, 0, 0); const n = new Date(); n.setHours(12, 0, 0, 0);
    const d = Math.round((n - t) / DAY);
    return d < 1 ? "today" : d === 1 ? "1 day ago" : d < 60 ? d + " days ago" : Math.floor(d / 30) + " months ago";
  }
  const say = (v, how) => { const d = toDate(v); return d ? d.toLocaleDateString("en-US", how) : str(v); };
  const shortDay = (v) => say(v, { month: "short", day: "numeric" });
  const weekDay = (v) => say(v, { weekday: "short", month: "short", day: "numeric" });
  const longDay = (v) => say(v, { weekday: "short", month: "short", day: "numeric", year: "numeric" });
  const clock = (d) => d.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" }).replace(/ /g, " ");
  const fullTime = (v) => { const d = toDate(v); return d ? longDay(v) + ", " + clock(d) : str(v); };
  const tomorrow = () => { const d = new Date(); d.setDate(d.getDate() + 1); return dayOf(d); };
  const https = (u) => { try { const x = new URL(str(u)); return x.protocol === "https:" ? x.href : ""; } catch (e) { return ""; } };
  // decision 179: whom a text goes to, named as the Texts tab lists the conversation (its name, or its numbers when it has none), never its own id
  const convs = { list: null, at: 0, asked: null };
  function convNames(force) {
    if (convs.asked || (convs.list && !force && Date.now() - convs.at < 60000)) return convs.asked || Promise.resolve(convs.list);
    convs.asked = desk.data("texts", {}).then((r) => { convs.list = Array.isArray(r) ? r : convs.list || []; convs.at = Date.now(); convs.asked = null; return convs.list; },
      () => { convs.list = convs.list || []; convs.at = Date.now(); convs.asked = null; return convs.list; });
    return convs.asked;
  }
  const inWords = (n) => (n.length < 2 ? n.join("") : n.slice(0, -1).join(", ") + " and " + n[n.length - 1]);
  function textTo(d) {                                    // null while the conversations are being read
    const id = str(d.conversation || list(d.to).find((x) => /^gl:/.test(str(x))) || ""), own = list(d.to).map(str).filter((x) => x && !/^gl:/.test(x));
    if (id && !convs.list) return null;
    const c = id ? convs.list.find((x) => str(x.conversation) === id) : null;
    if (!c) return own.length ? inWords(own) : "this conversation";
    const keys = list(c.people).map(str).filter(Boolean), name = str(c.subject) || keys.join(", ");      // the Texts tab's own name for it (texts.js)
    return (name || "this conversation") + (keys.length > 1 ? ", a group text" : "");
  }
  const people = (v) => list(v).map((p) => (p && typeof p === "object" ? p.email || p.address || p.name || "" : str(p))).filter(Boolean).join(", ");
  const kv = (k, v) => el("div", { class: "kv" }, el("b", {}, k + ":"), " " + str(v));
  const none = (t) => el("div", { class: "rd-none" }, t);
  function keep(k, v) {
    try {
      if (v !== undefined) { localStorage.setItem("deskcards-" + k, v); return v; }
      return localStorage.getItem("deskcards-" + k);
    } catch (e) { return null; }
  }
  // the words of an email that has only a web-page body; the parsed copy is never put on the page, so nothing in it runs
  function plain(h) {
    const d = new DOMParser().parseFromString(str(h).replace(/<(br|\/p|\/div|\/tr|\/li|\/h\d)\b[^>]*>/gi, "$&\n"), "text/html");
    d.querySelectorAll("script,style,head").forEach((n) => n.remove());
    return (d.body.textContent || "").replace(/[ \t]+\n/g, "\n").replace(/\n{3,}/g, "\n\n").trim();
  }
  function readDay(t) {
    t = t.trim(); if (!t) return null;
    const iso = t.match(/^(\d{4})-(\d\d?)-(\d\d?)$/);
    const d = iso ? new Date(+iso[1], iso[2] - 1, +iso[3]) : new Date(/\d{4}|\/\d\d$/.test(t) ? t : t + " " + new Date().getFullYear());
    return isNaN(d) ? null : d;
  }
  function readTime(t) {
    const m = t.trim().match(/^(\d{1,2})(?::(\d\d))?\s*(?:([ap])\.?m?\.?)?$/i); if (!m) return null;
    let h = +m[1]; const n = +(m[2] || 0);
    if (h > 23 || n > 59 || (m[3] && (h < 1 || h > 12))) return null;
    if (m[3]) h = (h % 12) + (/p/i.test(m[3]) ? 12 : 0);
    return [h, n];
  }

  function mount(host, opts) {
    const read = (p, a) => Promise.resolve().then(() => opts.read(p, a || {})).catch(() => null);
    const press = (k, a) => Promise.resolve().then(() => opts.press(k, a || {})).catch(() => null);
    const views = new Map();               // card id -> its view; a card's node is made once and then only changed
    // row 268: a card shown where the user asked for it (Settings, an add-on's section, under another card, the chat): the same card, moved there,
    // never a copy; out of the list while it is there, back in the list once that place is gone and the card is still open. card id -> {host, wrap}
    const placed = new Map();
    const lost = new Map(), told = new Map();      // draft id -> its press with no answer {what, at, print}; and what the desk said of it since
    let filter = "needs", sort = "newest", byKind = false, byArea = false, drafts = new Map(), loadedOnce = false, stopped = false, pointer = false;

    // ---------------------------------------------------------------------------------------------- the frame
    const look = el("select", { id: "look", "aria-label": "Style" }, LOOKS.map((l) => el("option", { value: l }, l.charAt(0).toUpperCase() + l.slice(1))));
    const pinbar = el("div", { id: "pinbar" },                // the two menus are shown in Settings only, which copies them from here
      el("header", { class: "mast" }, opts.title === "" ? null : el("h1", { id: "title" }, opts.title || "Your assistant"), el("span", { class: "mast-r", style: "display:none" }, look)));
    const count = el("span", { class: "n", id: "n-feed" }), line = el("p", { class: "cline", role: "status" }, "Reading the cards."), banner = el("p", { class: "cline", role: "status" });
    const filters = el("div", { class: "cfil", role: "group", "aria-label": "Which cards" }, FILTERS.map((f) =>
      el("button", { type: "button", class: "btn", "data-filter": f[0], "aria-pressed": String(f[0] === filter), on: { click: () => setFilter(f[0]) } }, f[1])));
    const filterPick = el("select", {}, FILTERS.map((f) => el("option", { value: f[0] }, f[1])));     // the same choices as a list, on a phone
    filterPick.value = filter; filterPick.onchange = () => setFilter(filterPick.value);
    // decision 114: one Areas button under the status buttons; it opens a tick list, All first, then each area with cards and its count; every area on until
    // you untick it. One line on every screen, never wrapping.
    let areasOff = new Set();
    try { areasOff = new Set(JSON.parse(keep("areas_off") || "[]")); } catch (e) { /* none remembered */ }
    const areaOf = (c) => str(c.area) || "No area";
    const areaBtn = el("button", { type: "button", class: "btn", "aria-haspopup": "true", "aria-expanded": "false" }, "Areas: All");
    const areaPop = el("div", { class: "apop", role: "group", "aria-label": "Areas shown", hidden: true });
    const areaRow = el("div", { class: "careas" }, areaBtn, areaPop);
    const openPop = (on) => { areaPop.hidden = !on; areaBtn.setAttribute("aria-expanded", String(on)); };
    areaBtn.addEventListener("click", () => openPop(areaPop.hidden));
    document.addEventListener("click", (e) => { if (!areaPop.hidden && !areaRow.contains(e.target)) openPop(false); });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !areaPop.hidden) { openPop(false); areaBtn.focus(); } });
    let areaKey = null;
    function areasSaved() { keep("areas_off", JSON.stringify([...areasOff])); areaKey = null; arrange(true); }
    function drawAreas() {
      const counts = new Map();
      [...views.values()].filter((v) => !v.absent).forEach((v) => { const a = areaOf(v.card); counts.set(a, (counts.get(a) || 0) + 1); });
      const names = [...counts.keys()].sort((a, b) => (a === "No area") - (b === "No area") || a.localeCompare(b));
      const key = JSON.stringify([[...counts], [...areasOff]]);
      if (key === areaKey) return;
      areaKey = key;
      const on = names.filter((a) => !areasOff.has(a)).length;
      areaBtn.textContent = on === names.length ? "Areas: All" : `Areas: ${on} of ${names.length}`;
      const tick = (label, checked, change) => { const b = el("input", { type: "checkbox" }); b.checked = checked; b.onchange = () => change(b.checked); return el("label", { class: "aline" }, b, label); };
      areaPop.replaceChildren(
        tick("All", on === names.length, () => { areasOff.clear(); areasSaved(); }),
        ...names.map((a) => tick(`${a} (${counts.get(a)})`, !areasOff.has(a), (c) => { if (c) areasOff.delete(a); else areasOff.add(a); areasSaved(); })));
    }
    const sortBy = el("select", {}, SORTS.map((s) => el("option", { value: s[0] }, s[1]))), kinds = el("input", { type: "checkbox" }), areas = el("input", { type: "checkbox" });
    const feed = el("div", { class: "feed", id: "feed" });
    let pages = 0, hasOlder = false;
    const olderBtn = el("button", { type: "button", class: "btn", hidden: true, on: { click: () => { olderBtn.disabled = true; pages++; refresh(); } } }, "Older cards");
    const rdBack = el("button", { class: "btn", id: "rd-back", type: "button" }, "Back to the card"), rdH = el("span", { class: "rd-h", id: "rd-h" }), rdBody = el("div", { id: "rd-body" });
    const reader = el("div", { class: "reader", id: "reader", hidden: true, role: "dialog", "aria-labelledby": "rd-h" }, el("div", { class: "rd-in" }, el("div", { class: "rd-bar" }, rdBack, rdH), rdBody));
    const root = el("div", { id: "deskcards", class: "deskroot" },
      el("div", { class: "wrap" }, pinbar, el("section", { "aria-labelledby": "fd-h", id: "sec-feed", style: "margin-top:14px" },
        el("div", { class: "sec-h" }, el("h2", { id: "fd-h" }, "Cards"), count), filters, areaRow,
        el("div", { class: "csort" }, el("label", { class: "cfil-pick" }, "Show", filterPick), el("label", {}, "Sort by", sortBy), el("label", {}, kinds, "Group by kind"), el("label", {}, areas, "Group by area")), banner, line, feed, olderBtn)), reader);
    const pick = (sel, choices) => { const v = choices.find((c) => c != null && [...sel.options].some((o) => o.value === c)); sel.value = v; };
    function applyStyle() {
      root.setAttribute("data-look", look.value); root.setAttribute("data-theme", THEME[look.value]);
      placed.forEach((p) => lookOf(p.wrap));
    }
    // a placed card's frame carries the look of the card page's root, so the card looks as it does in Cards (cards.css matches .cardplace as the root)
    function lookOf(w) { ["data-look", "data-theme", "data-size"].forEach((a) => { const x = root.getAttribute(a); if (x == null) w.removeAttribute(a); else w.setAttribute(a, x); }); }
    pick(look, [opts.look, keep("look"), "glass"]); applyStyle();       // what the desk has saved, then what this browser remembers
    look.onchange = () => { applyStyle(); keep("look", look.value); placeFan(); if (opts.onStyle) opts.onStyle(look.value); relook(); };      // the page's whole look first, so a card's frame takes all of it

    // ------------------------------------------------------------------- decision 183: what a smart card shows besides its words
    // A placed view: the page's own drawing of the thing itself, filled with this card's items. A file, an item found in the look-back and a mail
    // conversation open here as the reader opens them; the others are drawn by their own tab (opts.view).
    async function placeView(view, one, v) {
      if (v.kind === "file" || v.kind === "item") { one.append(await showSource(Object.assign({}, v.source, v.source && v.source.card_file ? { card: view.card.card } : {}), kindOf(view.card))); return; }
      if (v.kind === "thread" && v.channel === "email") { for (const s of list(v.messages)) one.append(await showSource(s, "email")); return; }
      const n = opts.view ? opts.view(v, view.card.card) : null;
      one.append(n || none("This can be seen in its own tab."));
    }
    function drawViews(view, box, vs) {
      vs = vs.filter((v) => v.kind !== "allow");             // the Allow lines are drawn with the card's own lines and buttons
      box.replaceChildren(...vs.map((v) => { const one = el("section", { class: "cview sunk col", "data-view": str(v.kind) }); placeView(view, one, v); return one; }));
      box.hidden = !vs.length;
    }
    // Rules applied: a link that opens the list of each rule that shaped the card, how it changed it and why
    function drawApplied(box, ra) {
      box.hidden = !ra.length;
      if (!ra.length) { box.replaceChildren(); return; }
      const all = el("div", { class: "col", hidden: true }, ra.map((a) => el("div", { class: "fact" }, el("span", { class: "lab" }, str(a.title || "Rule " + str(a.rule))),
        el("div", {}, el("div", {}, "How: " + str(a.how)), el("div", { class: "small" }, "Why: " + str(a.why))))));
      const link = el("a", { href: "#", class: "bgk", "aria-expanded": "false", on: { click: (e) => { e.preventDefault(); all.hidden = !all.hidden; link.setAttribute("aria-expanded", String(!all.hidden)); } } }, "Rules applied");
      box.replaceChildren(link, all);
    }
    // A card's own interface, in its own frame. It is drawn with the page's own style sheets and the page's own look, as the rest of the page is, and
    // carries no formatting of its own (the program refuses any). It can read through the door with a reading pass and hand the user's input back to
    // the card's helper; it cannot press, send or change anything. Its card is the one it is drawn on, never what its message says.
    // frame -> {card, version, pass, said}; a frame is found from the page, so a card drawn before it is put on the page keeps its frame
    const faces = new WeakMap();
    const faceFrames = () => [...document.querySelectorAll("iframe.cfacef")].filter((x) => faces.has(x));
    // a frame drawn in a folded card cannot measure itself; once it is shown (its width changes), it is asked to
    const faceWatch = window.ResizeObserver ? new ResizeObserver((es) => es.forEach((x) => { if (x.contentRect.width && x.target.contentWindow) x.target.contentWindow.postMessage({ measure: 1 }, "*"); })) : null;
    const esc = (s) => str(s).replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;");
    const attrs = (n) => (n ? [...n.attributes].filter((a) => a.name !== "style").map((a) => " " + a.name + '="' + esc(a.value) + '"').join("") : "");
    const outerRoot = () => (root.parentNode && root.parentNode.closest ? root.parentNode.closest("#root") : null);
    // The frame's first script, run before anything of the form's (decision 186). It takes the page's sheets as the frame's one sheet and freezes the
    // look: nothing the form does (a style element even with the key copied, a link, a style attribute or cssText, a sheet it makes or adopts, a rule
    // it inserts, an animation, a font, presentational attributes, a frame of its own) changes how it is drawn. It also tells the page of each real
    // press inside the frame, under a word only it holds, so a hand-back counts only after one (decision 187). Sent as its own text, so it keeps no
    // name from this file.
    function faceBoot(word) {
      "use strict";
      // Under the owner's rule "Fix principles first": every built-in the guard calls is taken here, at its first line, before any of the form's code
      // runs, and only these copies are called after it, so nothing the form's script replaces (a method or getter of a prototype, Reflect, Math, Map,
      // Array) reaches what the guard does. Its lists and records are objects with no prototype, filled by defineProperty, so no setter of the form's runs.
      var W = window, D = document, P = W.parent, O = Object, apply = Reflect.apply, dp = O.defineProperty, gd = O.getOwnPropertyDescriptor, names = O.getOwnPropertyNames,
        keysOf = O.keys, create = O.create, exec = RegExp.prototype.exec, trimS = String.prototype.trim, lowerS = String.prototype.toLowerCase, ceil = Math.ceil,
        wmGet = WeakMap.prototype.get, wmSet = WeakMap.prototype.set, MO = MutationObserver, moWatch = MO.prototype.observe, RO = W.ResizeObserver, roWatch = RO && RO.prototype.observe,
        listen = EventTarget.prototype.addEventListener, replaceSheet = CSSStyleSheet.prototype.replaceSync, make = Document.prototype.createElement, clone = Node.prototype.cloneNode,
        rmA = Element.prototype.removeAttribute, rmN = Element.prototype.remove, setA = Element.prototype.setAttribute, box = Element.prototype.getBoundingClientRect,
        qE = Element.prototype.querySelectorAll, qF = DocumentFragment.prototype.querySelectorAll, qD = Document.prototype.querySelectorAll, nnmItem = NamedNodeMap.prototype.item,
        nlItem = NodeList.prototype.item, iah = Element.prototype.insertAdjacentHTML, elRC = Element.prototype.replaceChildren, elRW = Element.prototype.replaceWith,
        elBefore = Element.prototype.before, elAfter = Element.prototype.after, elPrepend = Element.prototype.prepend, elAppend = Element.prototype.append,
        fragRC = DocumentFragment.prototype.replaceChildren;
      function getter(C, n) { var d = gd(C.prototype, n); return d && d.get; }
      var nodeType = getter(Node, "nodeType"), upOf = getter(Node, "parentNode"), attrsOf = getter(Element, "attributes"), tagOf = getter(Element, "localName"), idOf = getter(Element, "id"),
        bodyOf = getter(Document, "body"), nameOf = getter(Attr, "name"), valueOf = getter(Attr, "value"), nnmLen = getter(NamedNodeMap, "length"), nlLen = getter(NodeList, "length"),
        recType = getter(MutationRecord, "type"), recAdded = getter(MutationRecord, "addedNodes"), recTarget = getter(MutationRecord, "target"), evData = getter(MessageEvent, "data"),
        evSource = getter(MessageEvent, "source"), rectH = getter(DOMRectReadOnly, "height"), kids = getter(HTMLTemplateElement, "content"),
        innerD = gd(Element.prototype, "innerHTML"), outerD = gd(Element.prototype, "outerHTML"), shadowInner = W.ShadowRoot && gd(ShadowRoot.prototype, "innerHTML");
      function put(a, x) { dp(a, a.length, { __proto__: null, value: x, writable: true, enumerable: true, configurable: true }); }
      function test(re, s) { return apply(exec, re, [s]) !== null; }
      function isNode(n) { try { apply(nodeType, n, []); return true; } catch (x) { return false; } }
      var me = D.currentScript, keyed = D.querySelector("style");
      if (me) me.remove();                                       // its word goes with it; the form never reads it
      // the page's sheets, as a sheet the document adopts: no element holds it, so nothing done to the elements can take it away or change it
      var sheet = new CSSStyleSheet(), adopted = gd(Document.prototype, "adoptedStyleSheets");
      sheet.replaceSync(keyed ? keyed.textContent : "");
      adopted.set.call(D, [sheet]);
      if (keyed) { keyed.nonce = ""; keyed.remove(); }               // no key left to copy
      // the sheet is out of the form's reach: no list gives it, so no rule of it can be changed (a rule's style takes any property by name)
      var nothing = function () {};
      dp(Document.prototype, "adoptedStyleSheets", { get: function () { return O.freeze([]); }, set: nothing });
      // an element's own style and style map are a spare one's, never drawn: what the form writes there lands nowhere
      var spares = new WeakMap(), styleOf = gd(HTMLElement.prototype, "style").get, mapD = gd(HTMLElement.prototype, "attributeStyleMap"), mapOf = mapD && mapD.get;
      function spare(e) { var s = apply(wmGet, spares, [e]); if (!s) { s = apply(make, D, ["div"]); apply(wmSet, spares, [e, s]); } return s; }
      [W.HTMLElement, W.SVGElement, W.MathMLElement].forEach(function (C) {
        if (!C) return;
        dp(C.prototype, "style", { get: function () { return apply(styleOf, spare(this), []); }, set: nothing, configurable: false });
        if (mapOf) dp(C.prototype, "attributeStyleMap", { get: function () { return apply(mapOf, spare(this), []); }, configurable: false });
      });
      if (W.ShadowRoot) dp(ShadowRoot.prototype, "adoptedStyleSheets", { get: function () { return O.freeze([]); }, set: nothing });
      // whatever changes a look does nothing: every setter, and every method that sets, adds, removes, inserts or plays, on the style objects
      var CHANGES = /^(set|remove|insert|delete|add|append|replace|clear|play|update|reverse|pause|finish|cancel|commit|persist|animate|attachShadow|startViewTransition|execCommand|open|write|writeln|registerProperty)/;
      function freeze(proto, all) {
        if (!proto) return;
        names(proto).forEach(function (n) {
          var d = gd(proto, n);
          if (!d || !d.configurable || n === "constructor") return;
          if (d.set) dp(proto, n, { get: d.get, set: nothing, configurable: false });
          else if (typeof d.value === "function" && (all || CHANGES.test(n))) dp(proto, n, { value: function () { return undefined; }, writable: false, configurable: false });
        });
      }
      names(W).filter(function (n) { return /^(CSS\w*|StyleSheet|MediaList|StylePropertyMap|Animation|AnimationEffect|KeyframeEffect|FontFaceSet|ViewTransition)$/.test(n); })
        .forEach(function (n) { if (W[n] && W[n].prototype) freeze(W[n].prototype); });
      if (W.CSS) freeze(W.CSS);
      ["animate", "attachShadow", "setHTMLUnsafe", "setHTML"].forEach(function (n) { if (Element.prototype[n]) dp(Element.prototype, n, { value: function () { return undefined; }, writable: false, configurable: false }); });
      ["open", "write", "writeln", "execCommand", "startViewTransition"].forEach(function (n) { if (Document.prototype[n]) dp(Document.prototype, n, { value: function () { return undefined; }, writable: false, configurable: false }); });
      ["designMode", "fgColor", "bgColor", "linkColor", "alinkColor", "vlinkColor"].forEach(function (n) { var d = gd(Document.prototype, n); if (d && d.set) dp(Document.prototype, n, { get: d.get, set: nothing, configurable: false }); });
      // decision 186, an allow-list under the owner's rule "Fix principles first": only these tags, each with these attributes ("*": on any tag; any
      // aria- name), stay in the document; anything else (a look tag, a look attribute, a frame with another window's untouched style objects) is taken
      // out before it is drawn. The program refuses the same list where the form is written (cards.py INTERFACE_OK; a test keeps the two one).
      var OK = {"*":["id","class","title","hidden","role","tabindex","lang","aria-*"],"html":[],"head":[],"body":[],"script":[],"div":[],"span":[],"p":[],"br":[],"hr":[],"b":[],"strong":[],"i":[],"em":[],"h1":[],"h2":[],"h3":[],"ul":[],"ol":["start","reversed"],"li":["value"],"dl":[],"dt":[],"dd":[],"section":[],"article":[],"header":[],"footer":[],"table":[],"caption":[],"thead":[],"tbody":[],"tfoot":[],"tr":[],"th":["colspan","rowspan","headers","scope","abbr"],"td":["colspan","rowspan","headers"],"form":["name"],"fieldset":["name","disabled"],"legend":[],"label":["for"],"input":["type","name","value","checked","disabled","readonly","required","min","max","step","minlength","maxlength","pattern","placeholder","multiple","list","autocomplete","inputmode"],"select":["name","multiple","disabled","required"],"option":["value","selected","disabled","label"],"optgroup":["label","disabled"],"textarea":["name","placeholder","disabled","readonly","required","minlength","maxlength"],"button":["type","name","value","disabled"],"output":["for","name"],"details":["open"],"summary":[],"time":["datetime"],"meter":["value","min","max","low","high","optimum"],"progress":["value","max"],"a":["href"],"img":["src","alt"]};
      var ALLOW = O.create(null);                                // read with no prototype in the way, so nothing the form sets on one changes it
      O.keys(OK).forEach(function (t) { var m = O.create(null); OK["*"].concat(OK[t]).forEach(function (a) { m[a] = true; }); ALLOW[t] = m; });
      function every(n) {
        var out = [], t = isNode(n) ? apply(nodeType, n, []) : 0, rest = t === 1 ? apply(qE, n, ["*"]) : t === 11 ? apply(qF, n, ["*"]) : t === 9 ? apply(qD, n, ["*"]) : null;
        if (t === 1) put(out, n);
        if (rest) for (var i = 0, k = apply(nlLen, rest, []); i < k; i++) put(out, apply(nlItem, rest, [i]));
        return out;
      }
      // the page's two roots carry the page's look and theme; only the page sets them, so any other change to them is put back, and nothing else in
      // the frame may wear their id or class (a root of the form's own would choose another look or theme)
      var slots = [{ __proto__: null, id: "root", el: null, want: null }, { __proto__: null, id: "deskcards", el: null, want: null }];
      function slotOf(e) { if (!e) return null; for (var i = 0; i < 2; i++) if (slots[i].el === e) return slots[i]; return null; }
      function words(s) {
        var out = [], w = "";
        for (var i = 0; i < s.length; i++) { var ch = s[i]; if (ch === " " || ch === "\t" || ch === "\n" || ch === "\r" || ch === "\f") { if (w) put(out, w); w = ""; } else w += ch; }
        if (w) put(out, w);
        return out;
      }
      function rootClass() {
        var c = create(null);
        for (var i = 0; i < 2; i++) { var w = slots[i].want, ws = w && typeof w["class"] === "string" ? words(w["class"]) : []; for (var j = 0; j < ws.length; j++) c[ws[j]] = true; }
        return c;
      }
      var ARIA = /^aria-[a-z-]+$/, INSIDE = /^#/, CARRIED = /^data:image\//i, ROOTID = /^(root|deskcards)$/i;
      function fits(t, n, v) {
        v = apply(trimS, v, []);
        if (!(ALLOW[t][n] || test(ARIA, n))) return false;
        if (n === "href") return test(INSIDE, v);                                // no outside address: a link only within the form
        if (n === "src") return test(CARRIED, v);                                // a picture only carried in it
        return !(n === "id" && test(ROOTID, v));
      }
      // takes out what does not fit; true when the node it is given does not fit itself, so that node is never put in
      function clean(n) {
        var all = every(n), refused = false;
        for (var i = 0; i < all.length; i++) {
          var e = all[i];
          if (slotOf(e)) continue;
          var t = apply(tagOf, e, []);
          if (!ALLOW[t] || t === "*") { if (e === n) refused = true; apply(rmN, e, []); continue; }
          var map = apply(attrsOf, e, []), at = [], cw = rootClass(), j;
          for (j = 0; j < apply(nnmLen, map, []); j++) put(at, apply(nnmItem, map, [j]));
          for (j = 0; j < at.length; j++) {
            var an = apply(nameOf, at[j], []), av = apply(valueOf, at[j], []);
            if (!fits(t, an, av)) { apply(rmA, e, [an]); continue; }
            if (an !== "class") continue;
            var ws = words(av), was = "", keep = "";
            for (var k = 0; k < ws.length; k++) { was += (k ? " " : "") + ws[k]; if (!cw[ws[k]]) keep += (keep ? " " : "") + ws[k]; }
            if (keep !== was) apply(setA, e, ["class", keep]);
          }
        }
        return refused;
      }
      // a node that does not fit is never put in (a frame of the form's own would hand it another window's untouched built-ins)
      function guard(proto, n, pos) {
        var d = gd(proto, n);
        if (!d || typeof d.value !== "function") return;
        var f = d.value;
        dp(proto, n, { value: function () { for (var i = pos || 0; i < arguments.length; i++) if (clean(arguments[i])) return undefined; return apply(f, this, arguments); }, writable: false, configurable: false });
      }
      ["appendChild", "insertBefore", "replaceChild"].forEach(function (n) { guard(Node.prototype, n); });
      ["append", "prepend", "before", "after", "replaceWith", "replaceChildren", "insertAdjacentElement", "moveBefore"].forEach(function (n) { guard(Element.prototype, n, n === "insertAdjacentElement" ? 1 : 0); });
      ["append", "prepend", "replaceChildren"].forEach(function (n) { guard(DocumentFragment.prototype, n); guard(Document.prototype, n); });
      ["before", "after", "replaceWith"].forEach(function (n) { guard(CharacterData.prototype, n); });
      if (W.Range) { guard(Range.prototype, "insertNode"); guard(Range.prototype, "surroundContents"); }
      // markup put in as text is read into an unseen template first, cleaned, and only then put in
      var tpl = apply(make, D, ["template"]);
      function parsed(html) { var t = apply(clone, tpl, []); apply(innerD.set, t, ["" + html]); var f = apply(kids, t, []); clean(f); return f; }
      dp(Element.prototype, "innerHTML", { get: innerD.get, set: function (h) { var f = parsed(h); if (apply(tagOf, this, []) === "template") apply(fragRC, apply(kids, this, []), [f]); else apply(elRC, this, [f]); }, configurable: false });
      dp(Element.prototype, "outerHTML", { get: outerD.get, set: function (h) { apply(elRW, this, [parsed(h)]); }, configurable: false });
      dp(Element.prototype, "insertAdjacentHTML", { value: function (where, h) { var f = parsed(h), w = apply(lowerS, "" + where, []);
        if (w === "beforebegin") apply(elBefore, this, [f]); else if (w === "afterend") apply(elAfter, this, [f]); else if (w === "afterbegin") apply(elPrepend, this, [f]);
        else if (w === "beforeend") apply(elAppend, this, [f]); else apply(iah, this, [where, ""]); }, writable: false, configurable: false });
      if (shadowInner) dp(ShadowRoot.prototype, "innerHTML", { get: shadowInner.get, set: nothing, configurable: false });
      // and a look the parser or anything else puts in is taken out before it is drawn
      function snap(e) { var o = create(null), map = apply(attrsOf, e, []); for (var i = 0; i < apply(nnmLen, map, []); i++) { var a = apply(nnmItem, map, [i]); o[apply(nameOf, a, [])] = apply(valueOf, a, []); } return o; }
      // a root is held only where the page puts it: #root on the body, #deskcards on #root, the first of each
      function hold(e) {
        if (slotOf(e) || !isNode(e) || apply(nodeType, e, []) !== 1) return;
        var id = apply(idOf, e, []), up = apply(upOf, e, []);
        if (id === "root" && !slots[0].el && up === apply(bodyOf, D, [])) { slots[0].el = e; slots[0].want = snap(e); }
        else if (id === "deskcards" && !slots[1].el && up && up === slots[0].el) { slots[1].el = e; slots[1].want = snap(e); }
      }
      function back(e) {
        var want = slotOf(e).want, now = snap(e), ks = keysOf(now), i;
        for (i = 0; i < ks.length; i++) if (!(ks[i] in want)) apply(rmA, e, [ks[i]]);
        ks = keysOf(want);
        for (i = 0; i < ks.length; i++) if (now[ks[i]] !== want[ks[i]]) apply(setA, e, [ks[i], want[ks[i]]]);
      }
      var seen = new MO(function (rs) {
        for (var i = 0; i < rs.length; i++) {
          var r = rs[i];
          if (apply(recType, r, []) !== "attributes") {
            var added = apply(recAdded, r, []);
            for (var j = 0, k = apply(nlLen, added, []); j < k; j++) { var n = apply(nlItem, added, [j]), ns = every(n); for (var x = 0; x < ns.length; x++) hold(ns[x]); clean(n); }
            continue;
          }
          var tg = apply(recTarget, r, []);
          if (slotOf(tg)) back(tg); else clean(tg);
        }
      });
      apply(moWatch, seen, [D, { subtree: true, childList: true, attributes: true }]);
      clean(D.documentElement);
      // each real press in the frame, told to the page before the form's own handler runs
      apply(listen, W, ["click", function (e) { if (e.isTrusted) P.postMessage({ facePress: word }, "*"); }, true]);
      // decision 363 (the user's request 12/9, "make the date a hyperlink that opens the document that evidences that"): a link to #file:NAME (a file on this
      // card; "?page=N" after the name opens that page) or #mail:SOURCE (a source email) is told to the page on the user's real click, which opens it
      // there; the frame itself opens nothing
      var evTarget = getter(Event, "target"), evStop = Event.prototype.preventDefault, getA = Element.prototype.getAttribute;
      apply(listen, W, ["click", function (e) {
        if (!e.isTrusted) return;
        var n = apply(evTarget, e, []);
        for (var i = 0; n && i < 12; i++, n = apply(upOf, n, [])) {
          if (!isNode(n) || apply(nodeType, n, []) !== 1 || apply(tagOf, n, []) !== "a") continue;
          var h = apply(getA, n, ["href"]);
          if (typeof h === "string" && test(/^#(file|mail):./, h)) { apply(evStop, e, []); P.postMessage({ openSource: h.slice(0, 2000) }, "*"); }
          return;
        }
      }, true]);
      // only the page's own messages: a request to measure, and a new look (the roots' look and the sheet for that look alone)
      function ownOf(o, k) { var d = gd(o, k); return d ? d.value : undefined; }
      apply(listen, W, ["message", function (e) {
        if (!e.isTrusted || apply(evSource, e, []) !== P) return;
        var d = apply(evData, e, []);
        if (!d || typeof d !== "object") return;
        if (ownOf(d, "measure")) { tell(); return; }
        var css = ownOf(d, "sheet"), la = ownOf(d, "lookAttrs");
        if (typeof css === "string") apply(replaceSheet, sheet, [css]);
        if (!la || typeof la !== "object") return;
        var pairs = [ownOf(la, "outer"), ownOf(la, "inner")];
        for (var i = 0; i < 2; i++) {
          var s = slots[i], p = pairs[i];
          if (!s.el || !p || typeof p !== "object") continue;
          var want = create(null), ks = keysOf(p);
          want.id = s.id;
          for (var j = 0; j < ks.length; j++) { var v = ownOf(p, ks[j]); if (ks[j] !== "id" && ks[j] !== "style" && typeof v === "string") want[ks[j]] = v; }
          s.want = want;
          back(s.el);
        }
      }]);
      function tell() { var r = slots[0].el; P.postMessage({ faceHeight: r ? ceil(apply(rectH, apply(box, r, []), [])) : 0 }, "*"); }
      apply(listen, W, ["load", function () { tell(); if (RO && slots[0].el) apply(roWatch, new RO(tell), [slots[0].el]); }]);
    }
    const attrMap = (n) => { const o = {}; if (n) [...n.attributes].forEach((a) => { if (a.name !== "style") o[a.name] = a.value; }); return o; };
    // A frame with no origin of its own is refused linked sheets, so it gets the page's own sheets as their text, read from the page, under a key made
    // for this one drawing: only that text applies, and any style the form brings is refused (decision 186). Addresses in it point back to the page.
    // Decision 186, under the owner's rule "Fix principles first": the frame is given only the page's current look and theme. Each test the page's
    // sheets make of a look or theme (data-look, data-theme, and the classes light, looked, boxed and light-page) is decided here against the page's
    // roots as they are now: a selector that cannot hold now is left out, one that holds keeps its weight but tests nothing, and one that tests a look
    // anywhere but on a root is left out. So no attribute or class anywhere in the frame can choose another look or theme.
    const LOOKTEST = /\[data-(look|theme)(?:="([^"]*)")?\]|\.(light|looked|boxed|light-page)(?![\w-])/g, ANYLOOK = /data-(look|theme)|\.(light|looked|boxed|light-page)(?![\w-])/,
      YES = "\u0001y", NO = "\u0001n", NOT_YES = ":not(" + YES + ")", NOT_NO = ":not(" + NO + ")", IS_NO = new RegExp(":is\\(\\s*" + NO + "(\\s*,\\s*" + NO + ")*\\s*\\)", "g");
    const lookNow = () => ({ outer: attrMap(outerRoot()), inner: attrMap(root) });
    // a selector cut where one of `at` stands outside every bracket and quote: [piece, the character, piece, ...]
    function cut(s, at) {
      const out = []; let depth = 0, q = "", from = 0;
      for (let i = 0; i < s.length; i++) {
        const ch = s[i];
        if (ch === "\\") { i++; continue; }
        if (q) { if (ch === q) q = ""; continue; }
        if (ch === '"' || ch === "'") q = ch;
        else if (ch === "(" || ch === "[") depth++;
        else if (ch === ")" || ch === "]") depth--;
        else if (!depth && at.includes(ch)) { out.push(s.slice(from, i), ch); from = i + 1; }
      }
      out.push(s.slice(from));
      return out;
    }
    function outside(s, mark) { let depth = 0; for (let i = 0; i < s.length; i++) { if (s[i] === "(") depth++; else if (s[i] === ")") depth--; else if (!depth && s.startsWith(mark, i)) return true; } return false; }
    // one selector of a list, as it holds now; null when it cannot
    function nowOnly(sel, now) {
      let s = cut(sel, " >+~\n\t").map((seg, i) => {
        if (i % 2) return seg;
        const who = /(#deskcards|\.deskroot)(?![\w-])/.test(seg) ? now.inner : /(#root|\.desk)(?![\w-])/.test(seg) ? now.outer : /^(html|body)(?![\w-])/.test(seg) ? {} : null;
        if (!who) return seg;
        return seg.replace(LOOKTEST, (m, at, v, cls) => ((at ? ("data-" + at) in who && (v === undefined || who["data-" + at] === v) : (" " + (who.class || "") + " ").includes(" " + cls + " ")) ? YES : NO));
      }).join("");
      for (let was = ""; was !== s;) { was = s; s = s.split(NOT_YES).join(NO).split(NOT_NO).join(YES).replace(IS_NO, NO); }
      if (outside(s, NO) || ANYLOOK.test(s)) return null;
      return s.split(YES).join(":not(:nth-child(0))").split(NO).join(":nth-child(0)");
    }
    function nowRules(rules, now) {
      let out = "";
      for (const r of rules) {
        if (r instanceof CSSStyleRule) {
          const keep = cut(r.selectorText, ",").filter((p, i) => !(i % 2)).map((p) => nowOnly(p.trim(), now)).filter((p) => p !== null), t = r.cssText;
          const body = t.startsWith(r.selectorText) ? t.slice(r.selectorText.length) : t.slice(t.indexOf("{"));
          if (keep.length && !(r.cssRules && r.cssRules.length && ANYLOOK.test(body))) out += keep.join(", ") + body + "\n";
        } else if (r.cssRules) {
          const inner = nowRules(r.cssRules, now);
          if (inner) out += r.cssText.slice(0, r.cssText.indexOf("{")) + "{\n" + inner + "}\n";
        } else out += r.cssText + "\n";
      }
      return out;
    }
    function pageSheets(now) {
      let out = "";
      for (const s of document.styleSheets) {
        const base = s.href || location.href;
        let rules = null;
        try { rules = s.cssRules; } catch (e) { /* a sheet the page may not read is not the page's own */ }
        if (rules) out += nowRules(rules, now).replace(/url\((['"]?)([^'")]+)\1\)/g, (m, q, u) => 'url("' + new URL(u, base).href + '")');
      }
      // the page's two roots carry the page's frame (its padding, its full screen height, its backdrop); in a card they sit flush on the card instead
      return out + "html{color-scheme:normal!important}html,body{margin:0;background:transparent!important}#root,#deskcards{min-height:0!important;margin:0!important;padding:0!important;background:transparent!important}#root{display:flow-root!important}\n";
    }
    const randomWord = () => [...crypto.getRandomValues(new Uint8Array(16))].map((b) => b.toString(16).padStart(2, "0")).join("");
    function faceDoc(html, word) {
      const key = randomWord();
      const from = location.protocol === "file:" ? "file:" : location.origin + "/page/";
      const rules = "default-src 'none'; script-src 'unsafe-inline'; style-src 'nonce-" + key + "'; font-src " + from + "; img-src data: https:";      // row 307: pictures from the web too
      const outer = outerRoot();
      return '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="' + esc(rules) + '">' +
        '<style nonce="' + key + '">' + pageSheets(lookNow()).replace(/<\/style/gi, "<\\/style") + "</style><script>(" + faceBoot + ")(" + JSON.stringify(word) + ")<\/script></head><body>" +
        "<div" + attrs(outer).replace(/ id="[^"]*"/, "") + ' id="root"><div' + attrs(root).replace(/ id="[^"]*"/, "") + ' id="deskcards">' + ownOnly(html) + "</div></div></body></html>";      // the page's own two roots, so its sheets apply as on the page
    }
    // The form's markup is read here first, by a parser that never makes a shadow root of its own, and only what the interface allow-list gives (the
    // frame's own list, read from its boot) is put in the frame: a root the markup declares (template shadowrootmode) would be drawn by the frame's
    // parser before any of its checks, and without the page's sheets.
    const FACE_OK = JSON.parse(String(faceBoot).match(/var OK = (\{.*?\});/)[1]);
    function ownOnly(html) {
      const doc = new DOMParser().parseFromString("<!doctype html><body>" + str(html), "text/html");
      for (const e of [...doc.body.querySelectorAll("*")]) {
        const t = e.localName, ok = FACE_OK[t];
        if (!ok || t === "html" || t === "head" || t === "body") { e.remove(); continue; }
        for (const a of [...e.attributes]) if (!(FACE_OK["*"].includes(a.name) || ok.includes(a.name) || /^aria-[a-z-]+$/.test(a.name))) e.removeAttribute(a.name);
      }
      return doc.body.innerHTML;
    }
    function relook() {
      const lookAttrs = lookNow(), sheet = pageSheets(lookAttrs);       // the new look's roots and the sheet for that look alone
      faceFrames().forEach((fr) => { if (fr.contentWindow) fr.contentWindow.postMessage({ lookAttrs, sheet }, "*"); });
    }
    function drawFace(box, c) {
      const f = c.interface;
      if (faceWatch) box.querySelectorAll("iframe.cfacef").forEach((x) => faceWatch.unobserve(x));
      if (!f || c.status === "closed") { box.replaceChildren(); box.hidden = true; return; }
      const fr = el("iframe", { class: "cfacef", title: str(f.name), sandbox: "allow-scripts", referrerpolicy: "no-referrer" });
      fr.style.height = "220px";
      const said = el("span", { class: "nl", role: "status" });
      const word = randomWord();
      fr.srcdoc = faceDoc(f.html, word);
      faces.set(fr, { card: str(c.card), version: f.version, pass: null, said, word, pressed: 0 });
      if (faceWatch) faceWatch.observe(fr);
      box.replaceChildren(el("b", {}, str(f.name)), fr, said);
      box.hidden = false;
    }
    async function faceSaid(e) {
      const fr = faceFrames().find((x) => x.contentWindow === e.source), d = e.data || {};
      if (!fr) return;
      const f = faces.get(fr), view = views.get(f.card);
      // its height as its own style: the page's sheets overrule a height attribute
      if (typeof d.faceHeight === "number") { if (d.faceHeight <= 0) return;      // hidden, so not measured
        fr.style.height = Math.min(900, Math.max(40, Math.round(d.faceHeight) + 4)) + "px"; return; }
      if (d.facePress !== undefined) { if (d.facePress === f.word) f.pressed = performance.now(); return; }
      if (typeof d.hand === "string" && view) {
        // decision 187: a hand-back counts only from the user's own press inside this frame, just made: its boot told of a real press under its
        // word, the page holds the user's activation and the frame has the focus. Any other (one at load, on a timer, after a press elsewhere) is
        // dropped, so no helper turn starts and nothing is saved without the user. One press, one hand-back.
        const ua = navigator.userActivation, real = f.pressed > 0 && performance.now() - f.pressed < 3000 && !!ua && ua.isActive && document.activeElement === fr;
        if (!real) return;
        f.pressed = 0;
        f.said.textContent = "Handing it to this card.";
        const r = await hold(view, () => press("interface_use", { card: f.card, version: f.version, hand: d.hand.slice(0, 40), input: d.input === undefined ? null : d.input }));
        f.said.textContent = bad(r) ? unsure(r, "it was handed over", "Not handed over: ") : "Handed to this card. The answer comes on the card.";
        return;
      }
      // row 307: the interface may act, under the gate: its exact call goes on this card as an Allow, drawn by the assistant outside the frame, and
      // only the user's Allow there runs it. Offered only from the user's own press inside the frame, as a hand-back is.
      if (d.act && typeof d.act === "object") {
        const ua = navigator.userActivation, real = f.pressed > 0 && performance.now() - f.pressed < 3000 && !!ua && ua.isActive && document.activeElement === fr;
        const answer = (result) => { if (fr.contentWindow) fr.contentWindow.postMessage({ actAnswer: Object.assign({ id: d.id }, result) }, "*"); };
        if (!real) { answer({ ok: false, why: "An act is offered only from your own press inside it." }); return; }
        f.pressed = 0;
        const r = await press("interface_act", { card: f.card, version: f.version, tool: str(d.act.tool), input: d.act.input && typeof d.act.input === "object" ? d.act.input : {}, says: str(d.act.says) });
        answer(bad(r) ? { ok: false, why: why(r) } : { ok: true, waits: true });
        return;
      }
      // decision 363: a link in the frame to a file on this card or a source email opens it, from the user's own click inside this frame, as a hand-back does
      if (typeof d.openSource === "string" && view) {
        const ua = navigator.userActivation, real = f.pressed > 0 && performance.now() - f.pressed < 3000 && !!ua && ua.isActive && document.activeElement === fr;
        if (!real) return;
        f.pressed = 0;
        const m = /^#(file|mail):(.+)$/.exec(d.openSource);
        let src = null, page = 0;
        try {
          if (m && m[1] === "mail") { const x = JSON.parse(decodeURIComponent(m[2])); if (x && x.mailbox && x.message_id) src = { mailbox: str(x.mailbox), message_id: str(x.message_id), date: x.date }; }
          else if (m) { let nm = decodeURIComponent(m[2]); const pg = /\?page=(\d{1,5})$/.exec(nm); if (pg) { page = Number(pg[1]); nm = nm.slice(0, pg.index); } if (nm && nm === nm.split(/[\/]/).pop()) src = { card_file: nm, card: f.card }; }
        } catch (x) { src = null; }
        if (!src) { f.said.textContent = "That link does not go anywhere."; return; }
        if (src.card_file) { f.said.textContent = ""; openCardFile(src, page, f.said); } else openReader(fr, view, [src]);
        return;
      }
      if (d.read && typeof d.read === "object") {
        if (!f.pass) { const p = await read("interface_pass", { card: f.card }); f.pass = p && p.pass; }
        const args = Object.assign({}, d.read); delete args.tool;
        let result = { ok: false, why: "It could not be read." };
        if (f.pass) {
          try { result = await (await fetch("/door", { method: "POST", headers: { "Content-Type": "application/json", "X-Desk-Pass": f.pass }, body: JSON.stringify({ tool: str(d.read.tool), args }) })).json(); } catch (x) { /* stays could not be read */ }
        }
        if (fr.contentWindow) fr.contentWindow.postMessage({ readAnswer: { id: d.id, result } }, "*");
      }
    }
    window.addEventListener("message", faceSaid);
    { const was = keep("sort"), v = OLD_SORT[was] || was; if (SORTS.some((x) => x[0] === v)) { sort = v; sortBy.value = v; if (v !== was) keep("sort", v); } }
    sortBy.onchange = () => { sort = sortBy.value; keep("sort", sort); arrange(true); };       // kept when the browser lets it; the choice holds either way
    kinds.onchange = () => { byKind = kinds.checked; if (byKind) areas.checked = byArea = false; arrange(true); };
    areas.onchange = () => { byArea = areas.checked; if (byArea) kinds.checked = byKind = false; arrange(true); };      // one grouping at a time
    host.append(root);

    // ------------------------------------------------------------------------------- which cards, in what order
    // Someday, importance and a due date have no field of their own in the card's shape; only these four functions read them.
    function belongs(c) {
      return !areasOff.has(areaOf(c)) && byStatus(c);
    }
    function byStatus(c) {
      if (c.status === "closed") return filter === "done";
      if (filter === "all") return true;
      if (c.status === "open") return filter === "needs";
      const parts = [c].concat(list(c.sub_cards).filter((s) => s.state === "waiting")), whose = parts.some((p) => p.whose), until = parts.some((p) => p.until);
      return filter === "others" ? whose : filter === "waiting" ? !whose && until : filter === "someday" && !whose && !until;
    }
    const when = (v) => { const d = toDate(v); return d ? d.getTime() : 0; };
    const weight = (c) => (c.alert ? 8 : 0) + (c.due ? 4 : 0) + (c.tag === "need" ? 2 : c.tag === "q" ? 1 : 0);
    function dueAt(c) {
      const all = [c].concat(list(c.sub_cards)).filter((p) => p.state !== "closed").flatMap((p) => [p.until, p.event && p.event.start]).map(when).filter(Boolean);
      return c.due ? 0 : all.length ? Math.min.apply(null, all) : Infinity;
    }
    // where a card came from: email, then texts (and other channels), then the assistant's own cards (a kind, or no message behind it)
    const source = (c) => (c.kind || !c.about ? 2 : (c.about.channel || "email") === "email" ? 0 : 1);
    function order(a, b) {
      const newer = when(b.date) - when(a.date), x = dueAt(a), y = dueAt(b);
      if (sort === "newest") return newer;                       // decision 177: date means date, top and priority cards included
      if (sort === "oldest") return -newer;
      const top = (+b.top || 0) - (+a.top || 0);                  // a top card first (note 27): the countdown (2) above other top cards (1)
      if (top) return top;
      const first = sort === "importance" ? (b.priority ? 1 : 0) - (a.priority ? 1 : 0) : 0;      // priority people first under Importance only
      if (first) return first;
      if (sort === "importance") return weight(b) - weight(a) || newer;
      if (sort === "due") return (x === y ? 0 : x < y ? -1 : 1) || newer;
      if (sort === "source") return source(a) - source(b) || newer;
      return newer;
    }
    function setFilter(f) {
      filter = f; olderBtn.hidden = !hasOlder || f !== "done";
      [...filters.children].forEach((b) => b.setAttribute("aria-pressed", String(b.getAttribute("data-filter") === f)));
      filterPick.value = f;
      arrange(true);
    }
    // anew: another list was asked for. Otherwise the cards in the list go where the chosen order puts them (decision 151), and a card that has left the
    // list stays faded right after the card it was under until the list is asked for again; the card being read or typed in is never moved (below).
    // row 268: where a card is placed now, or null; a place no longer on the page gives the card back to the list
    function placeOf(id) {
      const k = str(id), p = placed.get(k); if (!p) return null;
      if (p.host.isConnected) return p;
      placed.delete(k); const v = views.get(k); if (v && p.wrap.contains(v.el)) v.el.remove(); p.wrap.remove();
      return null;
    }
    async function place(id, host) {
      const k = str(id);
      if (!views.has(k)) await refresh();
      const v = views.get(k); if (!v || !host || stopped) return false;
      let p = placed.get(k);
      if (!p || p.host !== host) { if (p) p.wrap.remove(); p = { host, wrap: el("div", { class: "deskroot cardplace" }) }; placed.set(k, p); }
      lookOf(p.wrap);
      if (p.wrap.parentNode !== host) host.append(p.wrap);
      if (v.el.parentNode !== p.wrap) p.wrap.append(v.el);
      v.unfade(); v.openHere();
      arrange(false);
      return true;
    }
    function arrange(anew) {
      drawAreas();
      if (anew) {
        closeFan();
        views.forEach((v, k) => {
          if (v.absent && !placeOf(k)) { v.el.remove(); views.delete(k); return; }
          if (placeOf(k)) return;
          if (belongs(v.card)) v.unfade(); else if (v.el.parentNode) { v.shut(); v.el.remove(); }
        });
      }
      const shown = [...views.values()].filter((v) => !placeOf(v.card.card) && (belongs(v.card) || v.el.parentNode === feed)), sorted = shown.slice().sort((a, b) => order(a.card, b.card));
      let want = sorted;
      if (!anew) {
        const onPage = shown.filter((v) => v.el.parentNode).sort((a, b) => (a.el.compareDocumentPosition(b.el) & 4 ? -1 : 1));
        want = sorted.filter((v) => belongs(v.card));
        onPage.forEach((v, i) => {                             // one that has left the list: after the card it was under
          if (belongs(v.card)) return;
          const above = onPage.slice(0, i).reverse().find((n) => want.includes(n));
          want.splice(above ? want.indexOf(above) + 1 : 0, 0, v);
        });
      }
      let nodes = want.map((v) => v.el);
      if (byKind || byArea) {
        const groups = new Map();
        want.forEach((v) => { const k = byArea ? str(v.card.area) || "No area" : str(v.card.tag_words) || "Other"; if (!groups.has(k)) groups.set(k, []); groups.get(k).push(v.el); });
        nodes = [...groups].flatMap(([k, els]) => [[...feed.children].find((n) => n.className === "ckind" && n.textContent === k) || el("h3", { class: "ckind" }, k)].concat(els));
      }
      [...feed.children].forEach((n) => { if (!nodes.includes(n)) n.remove(); });
      // only nodes out of place are moved, and never the one he is typing in or reading
      let at = nodes.findIndex((n) => n.contains(document.activeElement) && feed.contains(n));
      if (at < 0) at = Math.max(0, nodes.findIndex((n) => n.classList.contains("big") && feed.contains(n)));
      if (nodes.length) {
        if (!feed.contains(nodes[at])) feed.prepend(nodes[at]);
        for (let i = at - 1; i >= 0; i--) if (nodes[i].nextSibling !== nodes[i + 1]) feed.insertBefore(nodes[i], nodes[i + 1]);
        for (let i = at + 1; i < nodes.length; i++) if (nodes[i - 1].nextSibling !== nodes[i]) feed.insertBefore(nodes[i], nodes[i - 1].nextSibling);
      }
      count.textContent = String(want.filter((v) => belongs(v.card)).length);
      if (loadedOnce) line.textContent = want.length ? "" : "No cards here.";
    }

    // ------------------------------------------------------------------------------------ reading, and live changes
    let reading = null, again = false, timer = 0;
    function soon() { clearTimeout(timer); timer = setTimeout(refresh, 250); }
    function refresh() {
      if (reading) { again = true; return reading; }
      reading = (async () => {
        do { again = false; await readCards(); } while (again && !stopped);
      })().finally(() => { reading = null; });
      return reading;
    }
    // while a press has no answer, the page keeps asking the desk what happened
    let watching = 0;
    function watch() {
      if (watching || stopped) return;
      watching = setTimeout(async () => {
        await refresh(); watching = 0;
        if (lost.size || [...views.values()].some((v) => v.owed())) watch();
      }, LATE + 100);
    }
    async function readCards() {
      const began = Date.now(), r = await read("cards", {});
      if (stopped) return;
      if (bad(r) || !Array.isArray(r.cards)) { line.textContent = "The cards could not be read. " + why(r); return; }
      let next = r.next;                                       // closed cards come 100 at a time; the ones he asked for are read again too
      for (let i = 0; i < pages && next != null && !stopped; i++) {
        const p = await read("cards", { page: { before: next } });
        if (bad(p) || !Array.isArray(p.cards)) { line.textContent = "The older cards could not be read. " + why(p); return; }
        r.cards = r.cards.concat(p.cards); next = p.next;
      }
      if (stopped) return;
      hasOlder = next != null; olderBtn.disabled = false; olderBtn.hidden = !hasOlder || filter !== "done";
      const logs = r.cards.flatMap((c) => list(c && c.log).concat(list(c && c.sub_cards).flatMap((s) => list(s.log).concat({ draft: s.draft }))));
      if (drafts.size || lost.size || logs.some((l) => l && l.draft)) await readDrafts();
      while (pointer && !stopped) await new Promise((ok) => setTimeout(ok, 60));       // never change a button between press and release
      if (stopped) return;
      still(() => {
        const seen = new Set();
        r.cards.forEach((c) => {
          if (!c || c.card == null) return;
          const k = str(c.card); seen.add(k);
          if (views.has(k)) views.get(k).update(c, began); else views.set(k, cardView(c));
        });
        feed.querySelectorAll("[data-draft]").forEach((n) => n.sync());
        views.forEach((v, k) => { v.absent = !seen.has(k); if (v.absent && !v.el.parentNode) views.delete(k); });
        loadedOnce = true;
        arrange(false);
      });
    }
    async function readDrafts() {
      const began = Date.now(), r = await read("drafts", {});
      if (bad(r) || !Array.isArray(r.drafts)) return false;
      const next = new Map(r.drafts.map((d) => [str(d.id), d]));
      list(r.handovers).forEach((h) => { if (!next.has(str(h.id))) next.set(str(h.id), { id: h.id, state: h.state || "sent", gone: true }); });
      drafts = next;
      lost.forEach((l, k) => {
        const d = next.get(k), waits = d && !d.gone && (d.state === "waiting" || d.state === "not_sent"), same = waits && d.fingerprint === l.print;
        if ((same && began < l.at + LATE) || (d && d.state === "sending")) return;      // the press may still be on its way: not an answer yet
        lost.delete(k);
        const t = l.what === "save" ? (same ? "The assistant does not have the change." : waits ? "The assistant has the change. Nothing is sent yet." : "This draft is no longer waiting.")
          : l.what === "drop" ? (d ? (waits ? "Not dropped." : "") : "Dropped. Nothing was sent.") : waits ? "The assistant says this was not sent. Send is back." : "";
        if (t) told.set(k, t);
      });
      return true;
    }
    // makes a change without moving what he is looking at: what he types in, else a piece of the open card, else the first card in view
    function still(work) {
      const a = document.activeElement, open = [...views.values()].find((v) => v.big()), top = 0;
      const inView = (n) => { const b = n.getBoundingClientRect(); return b.height > 0 && b.bottom > top && b.top < innerHeight; };
      let mark = a && feed.contains(a) && inView(a) ? a : null;
      if (!mark && open && inView(open.el)) mark = [...open.el.querySelectorAll(".chead,.cwhat,.cbg,.copts,.scard,.ctim,.hlog,.hform")].find((n) => n.getBoundingClientRect().top >= top && inView(n)) || open.el;
      if (!mark) mark = [...feed.children].find(inView);
      const was = mark && mark.getBoundingClientRect().top;
      work();
      const now = mark && mark.isConnected ? mark.getBoundingClientRect() : null;
      if (now && now.height && Math.abs(now.top - was) > 0.5) window.scrollBy(0, now.top - was);
      placeFan();
    }
    function changed(ch) {
      if (stopped) return;
      ch = ch || {};
      if ("banner" in ch) banner.textContent = str(ch.banner);
      const v = ch.card != null && views.get(str(ch.card));
      if (v && ch.open_link) v.link(ch.open_link);
      if (ch.card != null && ch.show === "open") refresh().then(() => open(ch.card)); else soon();
    }
    // while a press is on its way, an older reading may not undo what he sees
    async function hold(view, go) { view.pending++; try { return await go(); } finally { view.pending--; if (!view.pending) soon(); } }

    // -------------------------------------------------------------------------------------------------- the reader
    let from = null, readNo = 0, urls = [];
    async function showSource(s, kind) {
      const box = el("article", { class: "mail-msg" });
      if (s && s.card_file) return showFile(s, box);                  // a file on the card itself (act attach, 0.1.35)
      if (!s || !s.message_id) { box.append(none("This line has no " + (kind === "email" ? "email" : "message") + " behind it.")); return box; }
      if (s.part || s.name) return showFile(s, box);
      if (s.channel && s.channel !== "email") {
        const r = await read("addition_message", { channel: s.channel, message_id: s.message_id }), m = Array.isArray(r) ? r[0] : null;
        if (!m) { box.append(none(Array.isArray(r) ? "This message is not in the assistant." : "This message could not be opened. " + why(r))); return box; }
        box.append(kv("From", m.from_key), kv("To", people(m.to_keys) || "(blank)"), kv("Date", fullTime(m.date)), kv("Attachments", list(m.attachments).map((a) => a.name || "a file").join(", ") || "none"),
          m.body ? el("pre", { class: "src-text" }, m.body) : none("This message has no words."));
        return box;
      }
      // the picture setting is read fresh, beside the email, as the Mail tab does (note 30)
      const [m, pictures] = await Promise.all([read("open_email", { mailbox: s.mailbox, message_id: s.message_id, date: s.date }), read("setting", { name: "load_email_pictures" })]);
      if (bad(m)) { box.append(none("This email could not be opened. " + why(m))); return box; }
      const body = m.text || plain(m.html), shown = (m.html || m.text) && opts.mailBody ? opts.mailBody(m, pictures === true) : null;     // the Mail tab's own body: its frame and picture rule
      box.append(el("div", { class: "ms" }, m.subject || "(no subject)"), kv("From", people(m.from)), kv("To", people(m.to) || "(blank)"));
      if (people(m.cc)) box.append(kv("Cc", people(m.cc)));
      box.append(kv("Date", fullTime(m.date || s.date) + " (received at " + str(s.mailbox) + ")"), kv("Subject", m.subject),
        kv("Attachments", m.attachments == null ? "not known" : list(m.attachments).map((a) => a.name || "a file with no name").join(", ") || "none"),
        shown || (body ? el("pre", { class: "src-text" }, body) : none(m.encrypted ? "This email is encrypted, so its text cannot be shown here." : "This email has no text.")));
      if (m.cut) box.append(none("This email's text was cut off here; the rest was not kept."));
      return box;
    }
    async function showFile(s, box) {
      const r = s.card_file ? await read("card_file", { card: s.card, name: s.card_file })
        : await read("attachment", { mailbox: s.mailbox, message_id: s.message_id, date: s.date, part: s.part, name: s.name });
      const name = (r && r.name) || s.card_file || s.name || "Attached file", type = str(r && r.type).split(";")[0].trim();
      if (bad(r) || !r.base64) { box.append(none(name + " could not be opened. " + why(r))); return box; }
      // row 308: a document is a link with its name that opens the whole document full size in a tab of its own, never a small viewer on the card;
      // a picture shows as itself, with the same link
      const bytes = Uint8Array.from(atob(r.base64), (c) => c.charCodeAt(0));
      const url = URL.createObjectURL(new Blob([bytes], { type: SHOWABLE.test(type) ? type : type || "application/octet-stream" }));
      const link = el("a", { class: "doclink", href: url, target: "_blank", rel: "noopener noreferrer", title: "Opens " + name + " full size in a new tab." }, name);
      if (!SHOWABLE.test(type) && !/^(application\/(msword|vnd\.)|text\/)/i.test(type)) link.setAttribute("download", name);     // the browser cannot show it: it is saved to open
      box.append(/^image/i.test(type) ? el("img", { class: "rd-file", src: url, alt: name }) : null, el("p", {}, link));
      return box;
    }
    // decision 363: a document opens full size in a tab of its own (as showFile's link does), straight from the user's click: the tab is opened at once,
    // while the click counts, and given the file when it is read; a page number goes after the file's address
    async function openCardFile(s, page, said) {
      const w = window.open("", "_blank");
      const r = await read("card_file", { card: s.card, name: s.card_file });
      const type = str(r && r.type).split(";")[0].trim() || "application/octet-stream";
      if (bad(r) || !r.base64) { if (w) w.close(); said.textContent = s.card_file + " could not be opened. " + why(r); return; }
      const url = URL.createObjectURL(new Blob([Uint8Array.from(atob(r.base64), (c) => c.charCodeAt(0))], { type }));
      if (!w) { said.textContent = "Your browser kept the new tab from opening. Allow tabs from this page and press the date again."; return; }
      w.opener = null; w.location.href = url + (page && /pdf/i.test(type) ? "#page=" + page : "");
    }
    async function openReader(a, view, sources) {
      const ss = list(sources).filter(Boolean); if (!ss.length) return;
      const mine = ++readNo, wait = el("div", { class: "rd-many" }, "Opening it.");
      from = { a, view }; rdH.textContent = str(view.card.title);
      rdBody.replaceChildren(...(ss.length > 1 ? [el("div", { class: "rd-many" }, "This line covers " + ss.length + (ss.every((s) => !s.channel || s.channel === "email") ? " emails." : " messages."))] : []), wait);
      reader.hidden = false; reader.scrollTop = 0; document.body.style.overflow = "hidden"; rdBack.focus();
      for (const s of ss) {                                   // one at a time, never a burst
        const box = await showSource(s, kindOf(view.card));
        if (mine !== readNo) return;
        rdBody.insertBefore(box, wait);
      }
      wait.remove();
    }
    function closeReader() {
      reader.hidden = true; document.body.style.overflow = ""; readNo++; rdBody.replaceChildren();
      urls.forEach((u) => URL.revokeObjectURL(u)); urls = [];
      if (!from) return;
      const f = from; from = null;
      f.view.el.scrollIntoView({ block: "start" });
      (f.a.isConnected ? f.a : f.view.head).focus({ preventScroll: true });
    }
    rdBack.onclick = closeReader;
    // a text opens its whole conversation in Texts, at that text (decision 170); an email or a file opens in the reader
    const isText = (s) => !!s && s.channel === "text" && !!s.message_id && !s.part && !s.name;
    const sourceLink = (view, words, sources) => el("a", { href: "#", class: "bgk", on: { click: (e) => {
      e.preventDefault();
      const ss = list(sources).filter(Boolean);
      if (opts.openText && ss.length && ss.every(isText)) opts.openText(ss[0].thread, ss[0].message_id);
      else openReader(e.currentTarget, view, sources);
    } } }, words);

    // ------------------------------------------------------------------- Hide these and Mark as spam: the two choices
    let openFan = null;
    function closeFan() {
      if (!openFan) return;
      const w = openFan; openFan = null; w.classList.remove("open");
      w.querySelector(".fan").remove(); w.querySelector(".fanl").remove(); if (w.fant) { w.fant.remove(); w.fant = null; }
      w.querySelector("button.opt").setAttribute("aria-expanded", "false");
    }
    // Hide these (note 50): what each choice hides on this card, with the card's own values; a title never shows on a touch screen,
    // so the line under the fan shows the same words
    function hideTitles(c) {
      const from = str(c.hide_from), subj = str(c.hide_subject), kind = str(c.hide_kind), n = kindOf(c), W = WORDS[n];
      const none = "There is no received message to hide by.";
      const t = {
        addr: from ? "Hide every " + W.one + " from " + from + ". It stays " + W.where + "; it just makes no cards." : none,
        email: n === "email",
      };
      if (!t.email) return t;                 // only an email has a subject and a kind (decision 194)
      t.subj = !from ? none : subj ? "Hide emails from " + from + ' whose subject contains "' + subj + '" (you can change the words before Save). Their other email still makes cards.' : "There is no subject to hide by.";
      t.kind = !from ? none : kind ? "Hide " + kind + " from " + from + "; their other email still makes cards." : "Hide this kind of mail from " + from + "; you write the kind before Save.";
      return t;
    }
    function placeFan() {
      if (!openFan) return;
      const w = openFan, fan = w.querySelector(".fan"), btn = w.querySelector("button.opt");
      const box = w.parentNode.getBoundingClientRect(), at = w.getBoundingClientRect();
      let x = (w.offsetWidth - fan.offsetWidth) / 2;
      x = Math.max(box.left - at.left, Math.min(x, box.right - at.left - fan.offsetWidth));
      fan.style.left = x + "px";
      w.querySelector(".fanl").replaceChildren(...[...fan.children].map((b) => {
        const l = document.createElementNS("http://www.w3.org/2000/svg", "line");
        l.setAttribute("x1", btn.offsetLeft + btn.offsetWidth / 2); l.setAttribute("y1", btn.offsetTop);
        l.setAttribute("x2", x + b.offsetLeft + b.offsetWidth / 2); l.setAttribute("y2", b.offsetTop + b.offsetHeight);
        return l;
      }));
    }
    function showFan(w) {
      const same = openFan === w; closeFan(); if (same) return;
      openFan = w; w.classList.add("open");
      const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"); svg.setAttribute("class", "fanl"); svg.setAttribute("aria-hidden", "true");
      const opt = w.querySelector("button.opt"), v = views.get(str((w.closest(".ecard") || { id: "" }).id).slice(5)), t = opt.spec && opt.spec.name === "hide" && v ? hideTitles(v.card) : null;
      // Hide these and Mark as spam alike: off an email card the one choice is its sender, named for its channel (decision 194); an email card keeps
      // Email address, Subject and, under Hide these, This kind
      const n = v ? kindOf(v.card) : "email";
      const names = n !== "email" ? [["addr", WORDS[n].by]] : [["addr", WORDS.email.by], ["subj", "Subject"]].concat(t && t.kind ? [["kind", "This kind"]] : []);
      const fan = el("span", { class: "fan" }, names.map((x) => el("button", { type: "button", class: "fanb", "data-fan": x[0], title: t ? t[x[0]] : null }, x[1])));
      w.append(svg, fan);
      if (t) {
        const tip = w.fant = el("span", { class: "fant small", role: "status", style: "display:block;flex-basis:100%;width:100%;font-size:12px;margin-top:4px" }, t.addr);
        const follow = (e) => { const b = e.target.closest && e.target.closest("button.fanb"); if (b) tip.textContent = b.title; };
        fan.addEventListener("mouseover", follow); fan.addEventListener("focusin", follow); fan.addEventListener("touchstart", follow, { passive: true });
        w.after(tip);
      }
      opt.setAttribute("aria-expanded", "true");
      placeFan(); clearOfTop(w);
    }
    function clearOfTop(e) {
      const gap = e.getBoundingClientRect().top;
      if (gap < 0) window.scrollBy(0, gap - 8);
    }
    function onKey(e) {
      if (e.key !== "Escape") return;
      if (!reader.hidden) closeReader();
      else if (openFan) { const b = openFan.querySelector("button.opt"); closeFan(); b.focus(); }
    }

    // ------------------------------------------------------------- a log: the card's record, and what he just did here
    // A line he adds here is matched to the record's own when the record has it, so it never shows twice.
    // place: where its drafts are drawn, each in its own email window (notes 32, 38); with none, in the log after their line
    function makeLog(box, view, scrolls, place) {
      let server = [], at = 0, rows = [], work = null;
      const both = place ? [box, place] : [box], drafted = (d) => both.flatMap((b) => [...b.querySelectorAll("[data-draft]")]).filter((n) => d == null || n.getAttribute("data-draft") === str(d));
      const down = () => { if (work) box.append(work); if (scrolls) box.scrollTop = box.scrollHeight; };
      const key = (l) => JSON.stringify([l.who, l.words, l.time, l.draft]);
      const row = (who, content) => el("div", { class: "m " + (who === "you" ? "you" : "assistant") }, content);
      const api = {
        // words: what the record may say for the same line; face: the button's name, if the record only names the button
        add(who, content, words, face) { const n = row(who, content); box.append(n); rows.push({ n, local: true, who, words, face }); down(); return n; },
        // the draft a line n brought (n: that line, if any): drawn once, in its own window, never inside the line
        draft(did, n) { const r = n && rows.find((x) => x.n === n); if (r) r.draft = did; if (!api.has(did)) { (place || box).append(draftBox(did, view)); down(); } },
        clear() { at = server.length; rows = []; work = null; box.replaceChildren(); if (place) place.replaceChildren(); },
        // has the desk's record shown the line he added here? null when the line is gone from this log
        recorded: (n) => { const r = rows.find((x) => x.n === n); return r ? !r.local : null; },
        busy(on) {
          if (on && !work) { work = row("card", "Working on it."); work.classList.add("cwork"); down(); } else if (!on && work) { work.remove(); work = null; }
        },
        dirty: () => both.some((b) => !!b.querySelector(".cform,.dedit,.pickday,.fld:not([disabled])") || (b.contains(document.activeElement) && document.activeElement.matches("input,textarea,select"))),
        has: (d) => drafted(d).length > 0,
        update(log) {
          const next = list(log);
          if (!server.every((l, i) => next[i] && key(next[i]) === key(l))) {      // the record was rewritten: show it again, once nothing is open in it
            if (api.dirty()) return;
            rows = rows.filter((r) => { if (!r.local) { r.n.remove(); if (r.draft != null) drafted(r.draft).forEach((n) => n.remove()); } return r.local; }); at = Math.min(at, next.length); server = next.slice(0, at);
          }
          const fresh = next.slice(server.length); server = next;
          fresh.forEach((l) => {
            const words = str(l.words), draft = l.draft != null && l.draft !== "" ? l.draft : null, you = l.who === "you";
            const mine = rows.find((r) => r.local && (r.who === "you") === you && r.words && (r.words === words || (you && r.face && words.includes(r.face))));
            if (mine) mine.local = false;
            if (draft != null && api.has(draft)) return;
            const n = mine ? mine.n : row(l.who, you ? words : D.fold(words));      // row 252: code folded away under the words
            const asked = [...rows].reverse().find((r) => r.who === "you");
            if (!mine) { box.append(n); rows.push({ n, local: false, who: l.who, words }); }
            if (draft != null) {
              api.draft(draft, n);
              const t = scrolls ? ownBecomes(drafts.get(str(draft)), view, asked && str(asked.words)) : ""; if (t) n.append(becomes(t));
            }
            if (l.undo != null) n.append(undoRow("Undo", () => press("undo", { entry: l.undo }), (r) => r && r.undone === true, "Undone.", view));
          });
          if (fresh.length) down();
          drafted().forEach((n) => n.sync());
        },
      };
      return api;
    }
    // what the main card becomes by a draft that one of its own buttons brought; asked: his last line before it, if the log has one
    function ownBecomes(d, view, asked) {
      if (!d || d.gone || (asked && !list(view.card.buttons).some((b) => b.kind !== "standard" && asked.startsWith("Do option ") && asked.includes(": " + str(b.face) + ".")))) return "";
      if (d.then !== "wait") return "Closed once the " + draftWords(d.kind).one + " goes.";
      const name = (str(d.wait_for) || people(d.to)).replace(/<.*/, "").trim().split(/[\s,]/)[0];
      return "Waiting for " + (name ? name + "'s" : "an") + " answer.";
    }
    function undoRow(word, go, good, said, view) {
      const note = el("span", { class: "nl", role: "status" }), b = el("button", { type: "button", class: "altbtn", on: { click: async () => {
        b.disabled = true; note.textContent = "";
        const r = await hold(view, go);
        if (good(r)) { b.remove(); note.textContent = said; } else offUntil(r, view, b, note, "that was done");
      } } }, word);
      return el("div", { class: "sendrow" }, b, note);
    }

    // a press in a log that did not work: its button is back at once, but with no answer only when the desk has been read again
    function offUntil(r, view, b, note, done, back) {
      note.textContent = unsure(r, done);
      if (!isLost(r)) { b.disabled = false; return; }
      view.late(() => { b.disabled = view.card.status === "closed"; const t = view.now(); if (b.isConnected) note.textContent = t; if (back) back(); });
    }

    // ------------------------------------------------------------------------------------------------------- a draft
    function draftBox(did, view) {
      const box = el("div", { class: "pv", "data-draft": str(did) }), key = str(did);
      const bar = (...k) => el("div", { class: "sendrow" }, k);
      const print = () => { const d = drafts.get(key); return (d ? JSON.stringify([d.fingerprint, d.state, d.send_on, d.why]) : "none") + lost.has(key); };
      let shown = "", editing = null, working = false;
      // the answer never came: Send stays off until a reading of the drafts says what happened
      const noAnswer = (what, d) => { told.delete(key); lost.set(key, { what, at: Date.now(), print: d.fingerprint }); watch(); };
      function paint(note) {
        const d = drafts.get(key), text = d && d.kind === "text", gap = lost.get(key);
        note = note || told.get(key);
        editing = null; shown = print(); box.replaceChildren();
        if (!d || d.gone) { box.append(el("span", { class: "pvh" }, note || (d && d.state === "sent" ? "Sent." : "This draft is no longer waiting."))); return; }
        const tt = text ? textTo(d) : "", dw = draftWords(d.kind), ev = d.event && typeof d.event === "object" ? d.event : {};
        if (text && tt === null) { convNames().then(() => { if (drafts.get(key) === d) paint(note); }); }
        const attach = list(d.files).length ? "Attach: " + d.files.map((f) => f.name).join(", ") + "\n" : "";
        const when = [ev.start, ev.end].map((x) => { const v = toDate(x); return v ? longDay(v) + (ev.all_day ? "" : " " + clock(v)) : ""; }).filter(Boolean).join(" to ");
        const t = dw.lines === "text" ? "To: " + (tt || "this conversation") + "\n\n" + str(d.body)
          : dw.lines === "email" ? "From: " + str(d.mailbox) + "\nTo: " + people(d.to) + "\n" + (people(d.cc) ? "Cc: " + people(d.cc) + "\n" : "") + (people(d.bcc) ? "Bcc: " + people(d.bcc) + "\n" : "") + "Subject: " + str(d.subject) + "\n" +
            attach + "\n" + str(d.body)
          : dw.lines === "event" ? [["Event", ev.title], ["When", when], ["Where", ev.place], ["Guests", people(ev.guests)], ["Change", ev.action]].filter((x) => str(x[1])).map((x) => x[0] + ": " + str(x[1])).join("\n") +
            (str(d.body) ? "\n\n" + str(d.body) : "")
          : "To: " + (people(d.to) || "this conversation") + "\n" + attach + "\n" + str(d.body);
        // the window's heading names whom it goes to now, from the draft itself (note 33)
        const to = text ? tt || "this conversation" : dw.lines === "event" ? people(ev.guests) || "no one yet" : dw.lines === "plain" ? people(d.to) || "this conversation" : people(d.to) || "no one yet";
        const top = el("span", { class: "pvh" }, dw.head + to + ". Ready, not sent. Send would send exactly this:"), said = el("span", { class: "nl", role: "status" }, note || "");
        box.append(top, el("div", { class: "pvt" }, t));
        if (working || d.state === "sending") { top.textContent = dw.one[0].toUpperCase() + dw.one.slice(1) + " being sent:"; box.append(bar(el("span", { class: "nl", role: "status" }, "Sending"))); return; }
        if (gap) {
          top.textContent = "Not known whether this " + { send: "went", save: "change was saved", drop: "was dropped" }[gap.what] + ". Send is off until the assistant says what happened.";
          said.textContent = "The assistant did not answer.";
          box.append(bar(el("button", { type: "button", class: "sendbtn", disabled: true }, "Send"), said)); return;
        }
        if (d.state === "not_known") {
          top.textContent = "Not known whether this went. Send is off until the assistant sees that it went, or you check.";
          const b = el("button", { type: "button", class: "altbtn", on: { click: async () => {
            b.hidden = true; const r = await hold(view, () => press("checked_not_sent", { draft: d.id })); await readDrafts(); paint(r && r.send_again ? "Noted. Send is back." : unsure(r, "the assistant noted that"));
          } } }, "I checked: it was not sent");
          box.append(bar(b, said)); return;
        }
        if (d.state === "not_sent" && !note) said.textContent = "Not sent" + (d.why ? ": " + d.why : "") + ". Send is back.";
        const send = el("button", { type: "button", class: "sendbtn", on: { click: async () => {
          if (working) return; working = true; told.delete(key); paint();
          const part = () => { if (box.closest(".scard")) view.part(); };
          part();
          const r = await press("send", { draft: { id: d.id, fingerprint: d.fingerprint } });
          if (isLost(r)) { noAnswer("send", d); working = false; await readDrafts(); paint(); refresh(); return; }
          const fresh = await readDrafts();
          working = false;
          if (r && r.sent === true) { if (!fresh || (drafts.get(key) && !drafts.get(key).gone)) drafts.set(key, { id: d.id, state: "sent", gone: true }); paint("Sent."); part(); }
          else if (r && r.sent === null) { if (!fresh) drafts.set(key, Object.assign({}, d, { state: "not_known", send_on: false })); paint(); }
          else if (!fresh && r.sent !== false && !r.refused) { noAnswer("send", d); paint(); }       // a fault on the way, and the draft cannot be read
          else { const now = drafts.get(key); paint(now && ["waiting", "not_sent"].includes(now.state) ? "Not sent: " + why(r) : ""); }
          refresh();
        } } }, "Send");
        if (d.send_on === false) send.disabled = true;
        const edit = EDITABLE.includes(d.kind) ? el("button", { type: "button", class: "sendbtn", on: { click: () => change(d) } }, "Edit") : null;
        const drop = el("button", { type: "button", class: "sendbtn", on: { click: async () => {
          drop.hidden = true; told.delete(key);                 // row 263: gone at its press
          const r = await hold(view, () => press("draft", { draft: { id: d.id, drop: true } }));
          if (isLost(r)) { noAnswer("drop", d); await readDrafts(); paint(); return; }
          if (bad(r)|| r.drafted === false) { drop.hidden = false; said.textContent = "Not dropped: " + why(r); return; }
          drafts.delete(key); paint("Dropped. Nothing was sent.");
        } } }, "Drop");
        box.append(bar(send, edit, drop, said));
      }
      function change(d) {
        told.delete(key);
        const f = {}, text = d.kind === "text", field = (k, l, v) => { f[k] = el("input", { class: "fld", type: "text" }); f[k].value = v; return el("label", {}, l, f[k]); };
        const body = el("textarea", { class: "fld", "aria-label": "Words" }), note = el("span", { class: "nl", role: "status" }); body.value = str(d.body);
        const save = el("button", { type: "button", class: "sendbtn", on: { click: async () => {
          save.hidden = true; told.delete(key); note.textContent = "";
          const split =(s) => s.split(/[,;](?=(?:[^"]*"[^"]*")*[^"]*$)/).map((x) => x.trim()).filter(Boolean);
          const draft = text ? { id: d.id, body: body.value } : { id: d.id, to: split(f.to.value), cc: split(f.cc.value), bcc: split(f.bcc.value), subject: f.subject.value, body: body.value };
          const r = await hold(view, () => press("draft", { draft }));
          if (isLost(r)) { noAnswer("save", drafts.get(key) || d); note.textContent = unsure(r, "this was saved"); return; }      // his words stay here
          if (bad(r)|| r.drafted === false) { save.hidden = false; note.textContent = "Not saved: " + why(r); return; }
          await readDrafts(); paint("Changed. Nothing is sent yet.");
        } } }, "Save");
        box.replaceChildren(el("span", { class: "pvh" }, "Change the draft. Nothing is sent."),
          el("div", { class: "dedit" }, text ? null : [field("to", "To", people(d.to)), field("cc", "Cc", people(d.cc)), field("bcc", "Bcc", people(d.bcc)), field("subject", "Subject", str(d.subject))], body),
          bar(save, el("button", { type: "button", class: "sendbtn", on: { click: () => paint() } }, "Cancel"), note));
        editing = () => { if (save.disabled && told.has(key) && !lost.has(key)) { save.disabled = false; note.textContent = told.get(key); } };
        body.focus();
      }
      box.sync = () => {
        if (editing) { editing(); return; }
        if (working || print() === shown) return;
        if (!/true$/.test(shown)) told.delete(key);            // what the desk said of an earlier press is old by now
        paint();
      };
      paint();
      return box;
    }

    // ------------------------------------------------------------------------------ the calendar form and the day picker
    function calForm(log, f, save, view) {
      const ev = Object.assign({}, f.event), s = toDate(ev.start), e = toDate(ev.end) || s, cals = list(f.calendars).filter((c) => c && c.writable !== false);
      if (!cals.length) { log.add("card", "There is no calendar you can write to, so nothing can be saved."); return; }
      const inp = (v) => { const i = el("input"); i.value = v; return i; };
      const title = inp(str(ev.title)), date = inp(s ? longDay(s) : ""), a = inp(s && !ev.all_day ? clock(s) : ""), b = inp(e && !ev.all_day ? clock(e) : ""), place = inp(str(ev.place));
      const set = cals.find((c) => str(c.id) === str(f.calendar));
      const cal = el("select", {}, set ? null : el("option", { value: "" }, "Pick one"), cals.map((c) => el("option", { value: str(c.id), selected: c === set }, c.name || c.id)));
      const all = ev.all_day ? el("input", { type: "checkbox", checked: true }) : null, note = el("span", { class: "bad", role: "status" });
      const la = el("label", { hidden: !!all }, "From ", a), lb = el("label", { hidden: !!all }, "To ", b);
      if (all) all.onchange = () => { la.hidden = lb.hidden = all.checked; };
      const mid = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()), days = s && e ? Math.round((mid(e) - mid(s)) / DAY) : 0;
      const go = el("button", { class: "savebtn", type: "button", on: { click: async () => {
        const allDay = !!(all && all.checked), d = readDay(date.value), t1 = allDay ? [0, 0] : readTime(a.value), t2 = allDay ? [0, 0] : readTime(b.value);
        note.textContent = !title.value.trim() ? "It needs a title." : !d ? "I cannot read that date. Write it like Thu, Dec 10, 2026." : !t1 || !t2 ? "I cannot read that time. Write it like 10:00 AM." : !cal.value ? "Pick a calendar." : "";
        if (note.textContent) return;
        const on = (n, t) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n, t[0], t[1]);
        const start = on(0, t1), end = allDay ? on(Math.max(days, 1), t2) : on(all ? 0 : days, t2);      // an all-day event ends on the day after its last
        if (end <= start) { note.textContent = "The end is not after the start."; return; }
        go.disabled = true;
        const r = await save({ event: Object.assign({}, ev, { title: title.value.trim(), start: start.getTime(), end: end.getTime(), all_day: allDay, place: place.value.trim() }), calendar: cal.value });
        if (r && r.done) { row.replaceChildren("On your " + cal.selectedOptions[0].textContent + " calendar, " + weekDay(start) + (allDay ? ", all day" : ", " + clock(start)) + "."); refresh(); }
        else offUntil(r, view, go, note, "this was saved");
      } } }, "Save to calendar");
      const row = log.add("card", el("div", { class: "cform" }, el("label", {}, "Title ", title), el("label", {}, "Date ", date), all ? el("label", {}, "All day ", all) : null, la, lb, el("label", {}, "Place ", place),
        el("label", {}, "Calendar ", cal), all && days > 1 ? el("div", {}, "It runs " + days + " days.") : null, f.repeat_words ? el("div", {}, f.repeat_words) : null,
        f.only_this_date ? el("div", {}, "Only this date is added.") : null, go, note));
    }
    // a day, one press to confirm; the day starts as the one given. state: what the card becomes; with it the words stay after the press
    // ready: Remind me's ready waits as buttons above the day (note 43)
    function dayPicker(log, words, start, face, save, view, state, ready) {
      const day = el("input", { type: "date", class: "fld pickday", min: tomorrow(), "aria-label": "Day" }), note = el("span", { class: "nl", role: "status" }); day.value = start;
      const put = async (v, b) => {
        b.disabled = true; const r = await save(v);
        if (r && r.done) { const t = "Comes back " + weekDay(v) + (/T/.test(v) ? ", " + clock(toDate(v)) : "") + "."; if (waits) waits.remove(); if (state) bar.replaceChildren(t); else row.replaceChildren(t); refresh(); } else offUntil(r, view, b, note, "this was saved");
      };
      const go = el("button", { type: "button", class: "sendbtn", on: { click: () => { if (!day.value) { note.textContent = "Pick a day."; return; } put(day.value, go); } } }, face);
      const waits = ready ? el("div", { class: "sendrow" }, readyWaits().map(([f, title, v]) => { const b = el("button", { type: "button", class: "altbtn rdy", title, on: { click: () => put(v, b) } }, f); return b; })) : null;
      const bar = el("div", { class: "sendrow" }, day, go, note), row = log.add("card", [words, waits, bar, state ? becomes(state) : null]);
      return row;
    }
    // [face, hover, until]: This afternoon at 1 PM (before noon only), Tomorrow at 8 AM on the next working day, Next week at 8 AM the next Monday
    function readyWaits() {
      const n = new Date(), at = (d, hr) => dayOf(d) + "T" + two(hr) + ":00", next = (k) => { const d = new Date(n); d.setDate(d.getDate() + k); return d; }, out = [];
      if (n.getHours() < 12) out.push(["This afternoon", "Back at 1:00 PM today.", at(n, 13)]);
      let k = 1; while (next(k).getDay() % 6 === 0) k++;
      out.push(["Tomorrow", "Back at 8 AM the next working day, " + weekDay(next(k)) + ".", at(next(k), 8)]);
      const m = next((8 - n.getDay()) % 7 || 7);
      out.push(["Next week", "Back at 8 AM next Monday, " + weekDay(m) + ".", at(m, 8)]);
      return out;
    }
    const becomes = (t) => el("div", { class: "stl" }, el("b", {}, "Card becomes:"), " " + t);

    function button(b, name) {
      const std = b.kind === "standard", n = el("button", { class: "btn opt " + (std ? "std" : "own"), type: "button", title: b.hover || null, "data-button": str(b.button) }, b.face);
      if (std) n.setAttribute(name, str(b.name));
      n.spec = b;
      return n;
    }
    // what a press will do, drawn under its button in plain words from the press's own items (shows; never the hover words)
    function withShows(b, n) {
      const s = list(b.shows).map(str).filter(Boolean), code = list(b.code).map(str).filter(Boolean);     // row 252: the exact calls, collapsed
      const fold = code.length ? D.fold("", code, "Show what it runs") : [];
      return s.length || code.length ? el("span", { class: "pshoww" }, n, s.length ? el("ul", { class: "pshows" }, s.map((l) => el("li", {}, D.fold(l)))) : null, ...fold.slice(1)) : n;
    }
    // what the desk answered, put in the log of the card or of the sub-card; gives true when the desk did it or took it on
    async function answer(r, view, log, words, state) {
      if (bad(r) || r.done === false || r.drafted === false) { log.add("card", no(r)); return false; }
      if (r.drafted != null) {
        await readDrafts();
        if (!log.has(r.drafted)) log.draft(r.drafted, log.add("card", [words, state ? becomes(state) : null]));
      } else if (r.queued != null) { if (words) log.add("card", [words, state ? becomes(state) : null]); view.where = log; log.busy(true); }
      else if (words || state) log.add("card", [words, state ? becomes(state) : null]);
      if (r.link) view.link(r.link, log);
      return true;
    }

    // ------------------------------------------------------------------------------------------------------- a card
    function cardView(first) {
      const view = { card: first, pending: 0, absent: false, where: null };
      const st = el("span"), ar = el("span", { class: "tag ar" }), who = el("span", { class: "who" }), due = el("span", { class: "tag due" }, "Due");
      const title = el("div", { class: "ctitle" }), note = el("div", { class: "cnote", hidden: true });
      const head = view.head = el("div", { class: "chead", role: "button", tabindex: "0", "aria-expanded": "false" }, el("div", { class: "top" }, st, ar, who, due), title, note);
      const fail = el("div", { class: "cfail", hidden: true });
      const cwl = el("ul", { class: "cwl" }), cown = el("div", { class: "cown" }), what = el("div", { class: "cwhat sec" }, cwl, cown);
      const bgt = el("button", { class: "btn bgt", type: "button" }), bgl = el("ul", { class: "bgl", hidden: true }), cbg = el("div", { class: "cbg" }, bgt, bgl);
      const cncl = el("ul"), cnc = el("div", { class: "ccnc", hidden: true }, el("b", {}, "Could not confirm"), cncl);
      const copts = el("div", { class: "copts" }), subs = el("div", { class: "subs" }), timing = el("span"), ctim = el("div", { class: "ctim" }, el("b", {}, "Timing"), " ", timing);
      const dwin = el("div", { class: "dwin" }), hlog = el("div", { class: "hlog", "aria-live": "polite" }), log = makeLog(hlog, view, true, dwin);      // dwin: the card's drafts, each its own email window
      const inp = el("input", { type: "text", autocomplete: "off", placeholder: "Talk to this card", "aria-label": "Talk to this card" });
      const form = el("form", { class: "hform" }, inp, el("button", { class: "btn", type: "submit" }, "Send"));
      const extra = el("div", { class: "cextra", hidden: true });
      const rasks = el("div", { class: "rasks", hidden: true });          // each rule this card proposed that waits, or on a rule's own card that rule (decision 182), drawn as the Rule book draws it
      // decision 183: the Rules applied link, the views the card places and its own interface, under What this is
      const crap = el("div", { class: "crap", hidden: true }), cviews = el("div", { class: "cviews col", hidden: true }), cface = el("div", { class: "cface col", hidden: true });
      const under = view.under = el("div", { class: "cunder" });        // row 269: a card asked for from this card's talk shows here, under its words
      const body = el("div", { class: "cbody", hidden: true }, fail, what, crap, cviews, cface, extra, cbg, cnc, copts, subs, rasks, ctim, hlog, dwin, form, under);
      const card = view.el = el("article", { class: "hcard ecard", id: "card-" + str(first.card) }, head, body);
      const parts = new Map(), was = {}, inside = (n) => n.contains(document.activeElement);
      let ticked = null;                       // what Hide the ticked ones did: its words and a Take back for each sender, shown once the card is closed
      let hasCnc = false, dueSeen = false, leaving = "", partAt = 0, keepRow = false, remindRow = null, waitRow = null;

      // ---- a button being worked on cannot start again: from its press until a reading of the card, begun after the desk took it on,
      // says the work is over. With no answer, until a reading begun LATE after. {at: which reading frees it, then: what to do then}
      const locks = new Map();
      const lock = (k) => { if (locks.has(k)) return false; locks.set(k, { at: Infinity }); markLocks(); return true; };
      function unlock(k, r, then) {
        if (isLost(r)) { locks.set(k, { at: Date.now() + LATE, then, owed: true }); watch(); } else if (r.queued != null && r.ok !== false) locks.set(k, { at: Date.now() }); else locks.delete(k);
        markLocks();
      }
      // row 263: a pressed button is gone from its press until its work is over, here and, by the record's pressed mark, in every other open tab
      // (only this card's own buttons: a card placed under it has its own)
      function markLocks() { card.querySelectorAll("button[data-lock]").forEach((b) => { if (b.closest(".ecard") === card) b.hidden = locks.has(b.getAttribute("data-lock")) || !!(b.spec && b.spec.pressed); }); }
      // row 271: a program's button (Approve, a rule's answer) that worked stays gone until the card's buttons are drawn anew without it or changed;
      // the record may still carry it for a moment, and a reading then must not bring it back
      const sigOf = (c) => JSON.stringify(list(c.buttons).map((b) => [b.button, b.face]));
      function keepGone(k) { locks.set(k, { at: Infinity, sig: sigOf(view.card), made: Date.now() }); markLocks(); }
      view.late = (then) => unlock(Symbol("late"), null, then);
      // the desk was read again after a press with no answer: where the card stands now. A kept row goes when the card is closed.
      view.now = () => {
        if (view.card.status === "closed" && keepRow) { keepRow = false; drawRow(); }
        return view.card.status === "open" ? BACK : "The assistant answers again. This card is " + view.card.status + " now.";
      };
      view.owed = () => [...locks.values()].some((l) => l.owed);
      const keyOf = (b, sub) => str(sub) + "/" + str(b.button);

      // ---- open and fold
      function setOpen(on) {
        body.hidden = !on; card.classList.toggle("big", on); head.setAttribute("aria-expanded", String(on));
        if (on) read("cards", { card: view.card.card });         // tells the desk it is open, which takes the Due tag off
        if (on) { note.hidden = true; if (view.card.due) { dueSeen = true; due.hidden = true; } if (view.card.failed) showFailedMail(); }
        else { if (openFan && card.contains(openFan)) closeFan(); if (leaving) { fade(leaving); leaving = ""; } if (keepRow) { keepRow = false; drawRow(); } }
      }
      view.big = () => !body.hidden;
      view.shut = () => { if (!body.hidden) setOpen(false); };
      view.unfade = () => { card.style.opacity = ""; note.hidden = true; leaving = ""; being(); };
      view.openHere = () => { if (body.hidden) setOpen(true); };          // a placed card opens where it is, folding nothing else (row 268)
      view.toggle = () => {
        const on = body.hidden;
        if (on && !placed.has(str(view.card.card))) views.forEach((o) => { if (o !== view && !placed.has(str(o.card.card)) && !o.el.contains(card)) o.shut(); });
        setOpen(on);
        if (on) clearOfTop(card);
      };
      function fade(t) { card.style.opacity = ".6"; note.textContent = t; note.hidden = false; }
      function done(t) { leaving = ""; setOpen(false); fade(t); away(); }
      // note 36: a folded card that no longer belongs to the list leaves it by itself once its closing line has shown for a moment
      function away() {
        clearTimeout(view.awayAt);
        view.awayAt = setTimeout(() => { if (stopped || view.big() || belongs(view.card) || !card.parentNode) return; card.remove(); arrange(false); }, 1500);
      }
      head.onclick = view.toggle;
      head.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); view.toggle(); } };
      bgt.onclick = () => { bgl.hidden = !bgl.hidden; cnc.hidden = bgl.hidden || !hasCnc; };
      const unwritten = () => view.card.status !== "closed" && !list(view.card.what).length && !view.card.failed;
      function being() {
        if (!body.hidden || leaving || card.style.opacity) return;
        if (unwritten()) { note.textContent = "Being written"; note.hidden = false; } else if (note.textContent === "Being written") note.hidden = true;
      }

      // ---- the card left the list: it folds by itself 0.7 seconds later (Got it folds it at once); when that was not his own press and he
      // is typing on it, only once he is out of the box. Folded, it leaves the list a moment later with no reload (note 36).
      const gone = () => (view.card.status === "waiting" ? "Off your list. It comes back when someone answers or a date comes." : list(view.card.sub_cards).length ? "Every part is closed, so the card is closed." : "This card is closed.");
      const typing = () => Date.now() - partAt > 20000 && inside(body) && document.activeElement.matches("input,textarea,select") && !!str(document.activeElement.value).trim();
      function left(before) {
        if (view.card.status === before) { if (leaving) foldSoon(); return; }
        if (view.card.status === "open") { view.unfade(); return; }
        if (before !== "open" || !card.parentNode) return;
        if (body.hidden) { if (!card.style.opacity) fade(gone()); away(); return; }
        leaving = gone();
        foldSoon();
      }
      function foldSoon() { setTimeout(() => { if (leaving && view.card.status !== "open" && !typing()) done(gone()); }, 700); }
      view.part = () => { partAt = Date.now(); if (leaving) foldSoon(); };
      // he pressed Hide these, Mark as spam or Unsubscribe: the row he pressed it in stays in front of him until the card is folded
      const drawRow = () => piece("buttons", [view.card.buttons, view.card.status === "closed"], (!!openFan && copts.contains(openFan)) || (keepRow && view.card.status === "closed"), drawButtons);

      // ---- draw it again from the record; a piece he has open or is typing in waits until he is out of it
      function piece(name, data, held, draw) {
        const k = JSON.stringify(data === undefined ? null : data);
        if (was[name] === k || held) return;
        was[name] = k; draw();
      }
      view.update = (c, began) => {
        if (view.pending) return;                              // the press on its way reads again when it is answered
        const before = view.card.status, about = c.about || {}, b = list(c.background), other = about.channel && about.channel !== "email";
        if (c.due && !view.card.due) dueSeen = view.big();
        view.card = c;
        st.className = "tag st" + (["need", "q", "fyi"].includes(c.tag) ? " " + (c.tag === "q" ? "ask" : c.tag) : ""); st.textContent = str(c.tag_words); st.hidden = !c.tag_words;
        ar.textContent = str(c.area); ar.hidden = !c.area;
        [st, ar].forEach((t) => t.classList.toggle("long", /\S{18}/.test(t.textContent)));      // only an unusually long word may break in a tag
        who.textContent = [str(c.sender), age(c.date)].filter(Boolean).join(", "); who.setAttribute("data-when", str(c.date));
        due.hidden = !c.due || dueSeen;
        title.textContent = str(c.title) || WORDS[kindOf(c)].title;
        const ownRule = list(c.rule_asks).some((r) => r.own);                    // decision 182: a rule's own card shows the rule as drawn below, not its words twice
        piece("what", [c.what, c.about, !!c.failed, ownRule], inside(what), () => {
          const own = list(c.lines).map((l) => str(l.line));                     // a line with its own buttons is shown with them, below
          cwl.replaceChildren(...(unwritten() ? ["Being written"] : ownRule ? [] : list(c.what).filter((w) => !own.includes(w))).map((w) => el("li", {}, D.fold(w))));
          cown.replaceChildren(...(about.message_id ? [sourceLink(view, !other ? "Open the email this card is about" : about.channel === "text" ? "Open the text this card is about" : "Open the message this card is about", c.about)] : []));
          cown.hidden = !about.message_id; what.hidden = !cwl.children.length && cown.hidden;
        });
        piece("extra", [c.ticks, c.lines, c.status === "closed"], inside(extra), drawExtra);
        piece("applied", c.rules_applied, false, () => drawApplied(crap, list(c.rules_applied)));
        piece("views", [c.views, c.card], inside(cviews) && document.activeElement.matches("textarea,input,select"), () => drawViews(view, cviews, list(c.views)));
        piece("face", [c.interface, c.status === "closed"], false, () => drawFace(cface, c));
        piece("bg", b, inside(bgl), () => {
          bgt.textContent = "Background (" + b.length + ")"; bgt.hidden = !b.length;          // no Background button with nothing in it
          bgl.replaceChildren(...b.map((l) => el("li", {}, el("span", { class: "src" }, shortDay(l.date)), " ", list(l.source).length ? sourceLink(view, str(l.words), l.source) : str(l.words))));
        });
        piece("cnc", c.could_not_confirm, false, () => { const x = list(c.could_not_confirm); cncl.replaceChildren(...x.map((w) => el("li", {}, w))); hasCnc = !!x.length; cnc.hidden = bgl.hidden || !hasCnc; });
        drawRow();
        piece("failed", c.failed, false, drawFailed);
        timing.textContent = str(c.timing); ctim.hidden = !c.timing;
        const ss = list(c.sub_cards), seen = new Set(ss.map((s) => str(s.sub_card)));
        subs.hidden = !ss.length;
        parts.forEach((p, k) => { if (!seen.has(k) && !p.held()) { p.el.remove(); parts.delete(k); } });
        ss.forEach((s) => { const k = str(s.sub_card); if (!parts.has(k)) { parts.set(k, subView(s)); subs.append(parts.get(k).el); } parts.get(k).update(s); });
        piece("rasks", [c.rule_asks, c.card], inside(rasks) && document.activeElement.matches("textarea,input"), () => {
          const ra = opts.ruleAsk ? list(c.rule_asks) : [];
          rasks.replaceChildren(...ra.map((r) => el("div", { class: "rask" }, opts.ruleAsk(r, c.card)))); rasks.hidden = !ra.length;
        });
        log.update(c.log);
        if (c.working) (view.where || log).busy(true); else { log.busy(false); parts.forEach((p) => p.log.busy(false)); view.where = null; }
        const free = began && !c.working ? [...locks].filter((l) => began > l[1].at) : [];
        free.forEach((l) => locks.delete(l[0]));
        locks.forEach((l, k) => { if (l.sig && (l.sig !== sigOf(c) || Date.now() - l.made > 60000)) locks.delete(k); });      // row 271
        markLocks(); being(); left(before);
        free.forEach((l) => { if (l[1].then) l[1].then(); });
      };
      // what only the desk's own cards have: the first day's list of senders with ticks, and the morning list with a button on each line
      function drawExtra() {
        const c = view.card, ticks = list(c.ticks), lines = list(c.lines);
        extra.hidden = !lines.length && (!ticks.length || c.status === "closed"); extra.replaceChildren();
        lines.forEach((l) => {
          const said = el("span", { class: "nl", role: "status" }), bs = [];
          const b = (face, go, good, words) => { const n = el("button", { type: "button", class: "altbtn", on: { click: async () => {
            bs.forEach((x) => { x.disabled = true; });
            const r = await hold(view, go); const ok = good(r); said.textContent = ok ? words(r) : unsure(r, "that was done", "Not done: "); if (!ok && !isLost(r)) bs.forEach((x) => { x.disabled = false; });
          } } }, face); bs.push(n); };
          if (l.undo != null) b("Undo", () => press("undo", { entry: l.undo }), (r) => !!r && r.undone === true, () => "Undone.");
          if (l.rule != null) b("That was wrong", () => press("rule_wrong", l.undo != null ? { rule: l.rule, action: l.undo } : { rule: l.rule }), (r) => !bad(r) && r.level != null,
            (r) => "That rule is back at level 1." + (r.undone === true ? " This one is undone." : r.undone === false ? " This one could not be undone: " + str(r.why) : ""));
          extra.append(el("div", { class: "m" }, str(l.line), el("div", { class: "sendrow" }, bs, said)));
        });
        if (ticked && c.status === "closed") {
          extra.hidden = false;
          extra.append(el("div", { class: "m" }, ticked.words, ticked.undos.map((u) => el("div", {}, u.name, undoRow("Take back", () => press("hide", { remove: u.undo }), (x) => !!(x && x.removed), "Taken back.", view)))));
        }
        if (!ticks.length || c.status === "closed") return;
        const boxes = ticks.map((t) => { const i = el("input", { type: "checkbox" }); i.checked = t.on !== false; return i; }), said = el("span", { class: "nl", role: "status" });
        const go = el("button", { type: "button", class: "savebtn", on: { click: async () => {
          go.disabled = true; boxes.forEach((i) => { i.disabled = true; });
          let n = 0; const not = [], undos = [];
          for (let i = 0; i < ticks.length; i++) {              // one at a time; a sender the desk refuses is named and gets cards
            if (!boxes[i].checked) continue;
            const r = await press("hide", { sender: ticks[i].sender, by: "address", why: "junk" });
            if (isLost(r)) { said.textContent = "The assistant did not answer. Press again: what is on the hide list already stays as it is."; go.disabled = false; boxes.forEach((x) => { x.disabled = false; }); return; }
            if (r && r.saved) { n++; if (r.undo != null) undos.push({ name: str(ticks[i].name || ticks[i].sender), undo: r.undo }); } else not.push(str(ticks[i].name || ticks[i].sender) + " (" + why(r) + ")");
          }
          const j = await hold(view, () => press("junk_all", {}));
          if (bad(j) || !j.went) { said.textContent = n + " hidden, but the mail that waits was not sorted yet: " + why(j); go.disabled = false; return; }
          said.textContent = n + (n === 1 ? " sender" : " senders") + " hidden. The rest is being sorted." + (not.length ? " Not hidden: " + not.join("; ") + "." : "");
          ticked = { words: said.textContent, undos };
        } } }, "Hide the ticked ones");
        extra.append(el("div", { class: "ticks" }, ticks.map((t, i) => el("label", {}, boxes[i], el("span", {}, str(t.name || t.sender), el("small", {}, " " + str(t.sender) + ", " + (t.n === 1 ? "1 email" : str(t.n) + " emails")))))), el("div", { class: "sendrow" }, go, said));
      }
      // Change it, on a rule's question: his own words in four boxes, sent with the question's own rule and answer
      async function changeRule(b) {
        const a = (b.does || {}).args || {}, r = await read("rules", { book: true }), rule = list(r && r.rules).find((x) => str(x.rule) === str(a.rule)) || {};
        const f = {}, said = el("span", { class: "nl", role: "status" }), names = [["when", "When"], ["do", "Do this"], ["because", "Because"], ["unless", "Unless"]];
        const go = el("button", { type: "button", class: "savebtn", on: { click: async () => {
          const text = {}; names.forEach((n) => { text[n[0]] = f[n[0]].value.trim(); });
          if (!text.when || !text.do) { said.textContent = "It needs at least When and Do this."; return; }
          go.disabled = true;
          const x = await hold(view, () => press("rule_confirm", { rule: a.rule, answer: "change", text, card: view.card.card }));
          if (bad(x)) { offUntil(x, view, go, said, "this was saved"); return; }
          said.textContent = "queued" in x ? "Your words are being checked against your other rules." : "Saved.";
        } } }, "Save my words");
        log.add("card", el("div", { class: "cform" }, names.map((n) => { const t = f[n[0]] = el("textarea", { rows: 2 }); t.value = str(rule[n[0]]); return el("label", {}, n[1] + " ", t); }), go, said));
      }
      function drawButtons() {
        const was1 = inside(copts) ? document.activeElement.getAttribute("data-button") : null;
        copts.replaceChildren(...(view.card.status === "closed" ? [el("button", { class: "btn opt std", type: "button", title: "Puts this card back on the list.", "data-reopen": true }, "Open again")]
          : list(view.card.buttons).map((b) => {
            const n = button(b, "data-std"); n.setAttribute("data-lock", keyOf(b));
            return b.kind === "standard" && (b.name === "hide" || b.name === "spam") ? el("span", { class: "fanw" }, n) : withShows(b, n);
          })));
        copts.hidden = !copts.children.length;
        markLocks();
        const n = was1 && row().find((x) => x.getAttribute("data-button") === was1); if (n) n.focus({ preventScroll: true });
      }
      // row 265: a button tagged as closing closes the card at its press, before the assistant answers; refused, the card opens again with the reason
      function shutAtPress(b) { leaving = ""; setOpen(false); fade("Closed with " + str(b.face) + "."); }
      function backIfRefused(r) {
        if (!(bad(r) || r.done === false) || (r && r.repeat)) return false;
        view.unfade(); if (body.hidden) setOpen(true); return true;
      }
      function drawFailed() {
        const f = view.card.failed; fail.hidden = !f; fail.replaceChildren(); if (!f) return;
        const said = el("span", { class: "nl", role: "status" });
        const b = f.try_again ? el("button", { type: "button", class: "btn opt std", on: { click: async () => {
          b.disabled = true; said.textContent = "Writing it again.";
          const r = await hold(view, () => press("retry", { card: view.card.card }));
          if (bad(r)) offUntil(r, view, b, said, "the assistant took that on");
        } } }, "Try again") : null;
        fail.append(el("span", {}, "This card could not be written: " + str(f.why))); if (b) fail.append(el("div", { class: "sendrow" }, b, said));
        if (view.big()) showFailedMail();
      }
      async function showFailedMail() {
        if (!view.card.about || fail.querySelector(".mail-msg") || fail.busy) return;
        fail.busy = true; const box = await showSource(view.card.about, kindOf(view.card)); fail.busy = false;
        if (view.card.failed && !fail.querySelector(".mail-msg")) still(() => fail.append(box));
      }

      // ---- presses on the card's own row
      const row = () => [...copts.querySelectorAll("button.opt")];
      const tell = (b, args) => hold(view, () => (b.kind === "standard" ? press("standard", Object.assign({ card: view.card.card, button: b.name }, args)) : press("card_button", Object.assign({ card: view.card.card, button: b.button }, args))));
      copts.onclick = async (e) => {
        const f = e.target.closest("button.fanb"), n = e.target.closest("button.opt");
        if (f) { fanPressed(f.closest(".fanw").querySelector("button.opt"), f); return; }
        if (!n) return;
        if (n.hasAttribute("data-reopen")) { reopen(n); return; }
        if (n.parentNode.classList.contains("fanw")) { showFan(n.parentNode); return; }
        closeFan();
        const b = n.spec, k = b.kind === "standard" ? b.name : "", w = stdSay(k, view.card), mine = "Do option " + (row().indexOf(n) + 1) + ": " + str(b.face) + ". " + str(b.hover), key = keyOf(b);
        if (k === "remind") {                                  // one picker: a second press goes to the one that is there
          const there = remindRow && remindRow.isConnected && remindRow.querySelector(".pickday");
          if (there) { there.focus(); return; }
        }
        if (b.does && b.does.call === "rules.confirm" && (b.does.args || {}).answer === "change") { changeRule(b); return; }
        if (!lock(key)) return;
        log.add("you", mine, mine, str(b.face));
        if (k === "remind") { locks.delete(key); markLocks(); remindRow = dayPicker(log, w[0], tomorrow(), "Remind me then", (until) => tell(b, { choice: { until } }), view, w[1], true); return; }
        if (k === "unsub") keepRow = true;
        const closing = !!b.closes_card && k !== "cal" && !(k === "got" && list(view.card.sub_cards).some((s) => s.state !== "closed"));
        if (closing) shutAtPress(b);
        log.busy(true);
        const r = await tell(b, {}); log.busy(false); unlock(key, r, () => log.add("card", view.now()));
        if (b.does && !bad(r) && r.done !== false && !isLost(r)) keepGone(key);        // row 271: a program's button that worked never comes back by itself
        if (closing && backIfRefused(r)) { log.add("card", no(r)); return; }
        if (r && r.form) { log.add("card", [w[0], becomes(w[1])]); calForm(log, r.form, (choice) => tell(b, { choice }), view); return; }
        if (k === "got" && r && r.done) { got(); return; }
        const okay = await answer(r, view, log, w[0], w[1]);
        await refresh();
        if (okay && k === "wait" && view.card.until) { if (waitRow && waitRow.querySelector(".pickday")) waitRow.remove(); waitRow = changeDay(log, view.card, (until) => tell(b, { choice: { until, whose: view.card.whose } })); }
      };
      // after Wait for reply, on the card or on a sub-card: whom it waits for, until when, and another day
      const changeDay = (l, c, save) => dayPicker(l, (c.whose ? "Waiting for " + c.whose + " until " : "Waiting until ") + weekDay(c.until) + ". Another day: ", dayOf(toDate(c.until)), "Change the day", save, view);
      // Got it on the main card of a card with sub-cards closes it only when every part is closed
      async function got() {
        await refresh();
        const c = view.card, ss = list(c.sub_cards), stays = c.status === "open" && ss.some((s) => s.state !== "closed");
        if (stays) { log.add("card", "Noted: you have seen this. The card stays while a part is open."); return; }
        log.add("card", c.status === "waiting" ? gone() : [stdSay("got", c)[0], becomes(STD.got[1])]);
        done(c.status === "waiting" ? gone() : "Closed with " + ((list(c.buttons).find((b) => b.name === "got") || {}).face || STD.got[0]) + "."); head.focus({ preventScroll: true }); clearOfTop(card);   // its own face, e.g. Not now
      }
      async function fanPressed(n, f) {
        const b = n.spec, how = f.getAttribute("data-fan"), hide = b.name === "hide", mine = "Do option " + (row().indexOf(n) + 1) + ": " + str(b.face) + ", " + f.textContent + ".", key = keyOf(b);
        if (!lock(key)) { closeFan(); return; }
        keepRow = true;
        log.add("you", mine, mine, str(b.face) + ", " + f.textContent);
        closeFan(); n.focus({ preventScroll: true }); log.busy(true);
        // the address the server hides by: the card's hide_from, from its last received message (note 50), never its first message's From line
        const a = view.card.about || {}, mail = a.message_id && (a.channel || "email") === "email";
        // This kind with the card's own kind words: this one press makes the rule and puts it in use (decisions 104, 105)
        const kindNow = how === "kind" && hide ? str(view.card.hide_kind).trim() : "";
        const closing = !!b.closes_card && (how === "addr" || !!kindNow);         // the choice that carries it closes the card at once (row 265)
        if (closing) shutAtPress(b);
        const r = await tell(b, how === "addr" ? { choice: { by: "address" } } : kindNow ? { choice: { by: "kind", words: kindNow } } : {});
        log.busy(false); unlock(key, r, () => log.add("card", view.now()));
        if (closing) backIfRefused(r);
        if (bad(r) || r.done === false) { log.add("card", no(r)); return; }
        const addr = str(view.card.hide_from) || str(r.sender) || str(view.card.sender) || "this sender", acct = mail && a.mailbox ? " (" + a.mailbox + ")" : "";
        // Take back also drops the rule this press made (decision 110)
        const back = (undo, rule) => (undo == null ? null : undoRow("Take back", () => press("hide", rule == null ? { remove: undo } : { remove: undo, rule }), (x) => !!(x && x.removed), "Taken back.", view));
        if (kindNow) {
          log.add("card", 'The rule is in use, at level 2, for ' + addr + ' only: when mail from this sender is "' + kindNow + '", hide it. That mail gets no cards and stays in your mailbox, and the morning summary lists what it hid. Other mail from this sender still comes. To change its words, open Settings, then Rule book.');
          return;
        }
        if (how === "addr") {
          const W = WORDS[kindOf(view.card)];
          log.add("card", [hide ? "There are no more cards for any " + (mail ? "mail" : W.one) + " from " + addr + ". All of it still arrives and stays " + W.where + acct + "."
            : "Everything from " + addr + " is hidden in your assistant from now on. Nothing is moved " + W.moved + ", and you can take it back.", back(r.undo, r.rule)]);
          return;
        }
        // Subject: the words it matches; This kind (Hide these only, note 27): the kind of mail, a rule he corrects before Save
        const kind = how === "kind", words = el("input", { type: "text", class: "fld", "aria-label": kind ? "The kind of mail" : "Words it matches in the subject" }),said = el("span", { class: "nl", role: "status" }), top = el("span", { class: "pvh" }, "Not saved yet.");
        words.value = kind ? str(view.card.hide_kind) || str(r.choose && r.choose.kind) : hide && "hide_subject" in view.card ? str(view.card.hide_subject) : str(r.choose && r.choose.words);
        const save = el("button", { class: "savebtn", type: "button", on: { click: async () => {
          const t = words.value.trim(); if (!t) { said.textContent = "It needs some words."; return; }
          save.disabled = words.disabled = true; said.textContent = "";
          const x = await tell(b, { choice: { by: kind ? "kind" : "subject", words: t } });
          if (x && x.done && kind) { words.replaceWith(t); save.closest(".pv").replaceWith(el("span", { class: "pvh" }, "Saved. The rule is in use, at level 2.")); }
          else if (x && x.done) { top.textContent = "Saved."; words.replaceWith(t); save.parentNode.replaceWith(back(x.undo, x.rule) || ""); }
          else { offUntil(x, view, save, said, "this was saved", () => { words.disabled = save.disabled; top.textContent = save.disabled ? "This card is closed now." : "Not saved yet."; }); words.disabled = save.disabled; if (isLost(x)) top.textContent = "Not known whether this was saved."; }
        } } }, "Save");
        if (kind) {
          log.add("card", ["A rule, for " + addr + " only: when mail from this sender is ", el("span", { class: "subjw" }, el("b", {}, '"', words, '"')), ", hide it. Write the kind of mail. Once you save it, the rule is in use: that mail gets no cards and stays in your mailbox, and the morning summary lists what it hid. Other mail from this sender still comes.",
            el("div", { class: "pv" }, top, el("div", { class: "sendrow" }, save, said))]);
          return;
        }
        log.add("card", ["For " + addr + " only. Words it matches in the subject: ", el("span", { class: "subjw" }, el("b", {}, '"', words, '"'), "."), " " + (hide
          ? "Mail from this sender with those words gets no cards and stays in your mailbox." : "Mail from this sender with those words is hidden in your assistant, and you can take it back.") + " Other mail from this sender still comes.",
          el("div", { class: "pv" }, top, el("div", { class: "sendrow" }, save, said))]);
      }
      async function reopen(n, words) {
        if (n) n.disabled = true;
        const r = await hold(view, () => press("reopen", words ? { card: view.card.card, words } : { card: view.card.card }));
        if (n) n.disabled = false;
        if (bad(r) || r.card == null) { log.add("card", no(r)); return isLost(r) ? null : false; }
        await refresh(); if (str(r.card) !== str(view.card.card)) open(r.card);
        return true;
      }
      view.link = (u, l) => {
        const safe = https(u); if (!safe || [...card.querySelectorAll(".m a")].some((a) => a.href === safe)) return;
        (l || log).add("card", ["This needs a web page. Open it here: ", el("a", { href: safe, target: "_blank", rel: "noopener noreferrer" }, safe)]);
      };
      async function typed(i, l, sub) {
        const t = i.value.trim(); if (!t) return; i.value = "";
        const n = l.add("you", t, t);
        // no answer: his words go back in the box only when the desk, read again, has no record of them
        const look = () => view.late(() => {
          const has = l.recorded(n); if (has == null) return;
          l.add("card", has ? "The assistant answers again: it has your words." : "The assistant answers again: it has no record of those words." + (i.value ? "" : " They are back in the box.")); if (!has && !i.value) i.value = t;
        });
        if (view.card.status === "closed" && sub == null) { const x = await reopen(null, t); if (x === null) look(); else if (!x && !i.value) i.value = t; return; }
        view.where = l; l.busy(true);
        const r = await hold(view, () => press("say", sub == null ? { card: view.card.card, words: t } : { card: view.card.card, words: t, sub_card: sub }));
        if (isLost(r)) { l.busy(false); l.add("card", no("Not known whether that reached the card. The assistant did not answer.")); look(); return; }
        if (bad(r)) { view.where = null; l.busy(false); l.add("card", no("That did not reach the card. " + why(r))); if (!i.value) i.value = t; }
      }
      form.onsubmit = (e) => { e.preventDefault(); typed(inp, log); };

      // ---- sub-cards
      function subView(s0) {
        const name = el("b"), sst = el("span", { class: "sst" }), h = el("div", { class: "shead" }, el("span", { class: "sic", "aria-hidden": "true" }), name, sst);
        const stx = el("div", { class: "stx" }), sopts = el("div", { class: "sopts" }), slog = el("div", { class: "slog", "aria-live": "polite" }), l = makeLog(slog, view, false);
        const i = el("input", { type: "text", autocomplete: "off", placeholder: "Talk about this part" }), f = el("form", { class: "sform" }, i, el("button", { class: "btn", type: "submit" }, "Send"));
        const dbox = el("div", { class: "slog", "aria-live": "polite" }), dlog = makeLog(dbox, view, false);      // under the head of a part he just set waiting: the day change
        const sb = el("div", { class: "sbody" }, stx, sopts, slog, f), x = el("section", { class: "scard", "data-sub": str(s0.sub_card) }, h, sb, dbox);
        const state = () => x.getAttribute("data-state");
        let s = s0, buttons = "", fresh = true, pressed = false;
        function paint(to, words) {
          x.setAttribute("data-state", to); x.setAttribute("data-line", words || "");
          sst.textContent = to === "open" ? "Open" : to === "waiting" ? words : "Closed: " + words;
          sb.hidden = to !== "open";
          if (to === "open") { h.removeAttribute("role"); h.removeAttribute("tabindex"); } else { h.setAttribute("role", "button"); h.setAttribute("tabindex", "0"); }
        }
        // he is typing here, or has a form open here, and did not press anything that ends it
        const held = () => state() === "open" && !pressed && (!!i.value.trim() || document.activeElement === i || l.dirty());
        function update(next) {
          s = next; const to = ["waiting", "closed"].includes(s.state) ? s.state : "open";
          name.textContent = str(s.name); i.setAttribute("aria-label", "Talk about: " + str(s.name)); stx.textContent = str(s.question); stx.hidden = !s.question;
          const words = to === "waiting" ? (s.whose ? "Waiting for " + s.whose + (s.until ? " until " + weekDay(s.until) : "") : str(s.line) || (s.until ? "Back " + weekDay(s.until) : "Waiting")) : str(s.line);
          if (to === "open" || !held()) paint(to, words);
          if (to !== "open") pressed = false;
          if (to !== "waiting") dlog.clear();
          const k = JSON.stringify(s.buttons || []);
          if (k !== buttons && !inside(sopts)) { buttons = k; sopts.replaceChildren(...list(s.buttons).map((b) => { const n = button(b, "data-act"); n.setAttribute("data-lock", keyOf(b, s.sub_card)); return withShows(b, n); })); sopts.hidden = !sopts.children.length; }
          l.update(s.log);
          if (fresh && s.draft && to === "open" && !l.has(s.draft)) l.draft(s.draft);
          fresh = false;
        }
        async function openPart() {
          if (state() === "open") return;
          const old = [state(), x.getAttribute("data-line")];
          l.clear(); dlog.clear(); paint("open"); card.style.opacity = ""; leaving = "";
          const r = await hold(view, () => press("sub_open", { card: view.card.card, sub_card: s.sub_card }));
          if (bad(r) || r.sub_card == null) { paint(old[0], old[1]); log.add("card", no(unsure(r, "that part opened", "That part did not open. "))); if (isLost(r)) view.late(); }
        }
        h.onclick = openPart;
        h.onkeydown = (e) => { if (state() !== "open" && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); openPart(); } };
        sopts.onclick = async (e) => {
          const n = e.target.closest("button.opt"); if (!n) return;
          const b = n.spec, k = b.kind === "standard" ? b.name : "", key = keyOf(b, s.sub_card);
          if (!lock(key)) return;
          l.clear();
          const go = async (choice) => {
            const r = await tell(b, choice ? { sub_card: s.sub_card, choice } : { sub_card: s.sub_card });
            if (r && r.done) { pressed = true; view.part(); }
            else if (choice && isLost(r)) { pressed = true; view.late(() => { pressed = false; }); }      // if the desk did it, the next reading closes the part
            return r;
          };
          if (k === "remind") { locks.delete(key); markLocks(); dayPicker(l, "This part comes back tomorrow, or on a day you pick.", tomorrow(), "Remind me then", (until) => go({ until }), view, null, true); return; }
          l.busy(true);
          const r = await go(); l.busy(false); unlock(key, r, () => l.add("card", BACK));
          if (r && r.form) { calForm(l, r.form, go, view); return; }
          const okay = await answer(r, view, l, "", "");
          await refresh();
          if (okay && k === "wait" && s.state === "waiting" && s.until) { dlog.clear(); changeDay(dlog, s, (until) => go({ until, whose: s.whose })); }
        };
        f.onsubmit = (e) => { e.preventDefault(); typed(i, l, s.sub_card); };
        return { el: x, log: l, held, update };
      }
      view.update(first);
      return view;
    }

    function open(cardId) {
      const v = views.get(str(cardId)); if (!v) return false;
      if (!v.el.parentNode) setFilter(v.card.status === "closed" ? "done" : "all");
      if (!v.big()) v.toggle(); else clearOfTop(v.el);
      v.head.focus({ preventScroll: true });
      return true;
    }

    // what had to wait while he was typing is drawn a moment after he is out of it, from what was already read
    let later = 0;
    const redraw = () => { if (stopped || pointer) return; still(() => views.forEach((v) => { if (!v.absent) v.update(v.card); })); };
    feed.addEventListener("focusout", () => { clearTimeout(later); later = setTimeout(redraw, 500); });
    const down = () => { pointer = true; }, up = () => { setTimeout(() => { pointer = false; }, 0); };
    root.addEventListener("pointerdown", down);
    document.addEventListener("pointerup", up); document.addEventListener("pointercancel", up); document.addEventListener("dragend", up);
    window.addEventListener("resize", placeFan); window.addEventListener("blur", up); document.addEventListener("keydown", onKey);
    const unlisten = opts.listen && opts.listen(changed);
    refresh();
    return {
      open: (c) => (views.has(str(c)) ? Promise.resolve(open(c)) : refresh().then(() => open(c))),
      // row 268: the card shown and open in host, where the user asked for it, and not in the list while it is there; under(c): the place under
      // card c's own words, for a card asked for from that card (row 269)
      place: (c, host) => place(c, host),
      under: (c) => { const v = views.get(str(c)); return v && v.el.isConnected ? v.under : null; },
      refresh,
      current: () => { const v = [...views.values()].find((x) => x.big()); return v ? str(v.card.card) : null; },       // the open card, for "this card" in the chat
      stop() {
        stopped = true; clearTimeout(timer); clearTimeout(later); clearTimeout(watching);
        document.removeEventListener("pointerup", up); document.removeEventListener("pointercancel", up); document.removeEventListener("dragend", up);
        window.removeEventListener("message", faceSaid);
        if (faceWatch) faceWatch.disconnect();
        window.removeEventListener("resize", placeFan); window.removeEventListener("blur", up); document.removeEventListener("keydown", onKey);
        if (!reader.hidden) closeReader();
        if (typeof unlisten === "function") unlisten();
        root.remove();
      },
    };
  }
  return { mount };
})();
