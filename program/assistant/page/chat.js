// The top chat: what you type and the answers, what was done with its Undo, drafts waiting for your Send, and lists that wait for one press.
"use strict";
(function () {
  const C = { lines: [], more: false, extra: [], lists: new Map(), open: false, busy: false };
  const SHOWN = innerWidth <= 600 ? 1 : 4;                              // lines in view until you ask for earlier ones

  async function load(before) {
    const r = await desk.data("chat", before ? { before, n: 50 } : { n: 50 });
    if (D.bad(r) || !Array.isArray(r.lines)) { C.said.textContent = "The chat could not be read. " + D.why(r); return false; }
    C.said.textContent = "";
    if (before) C.lines = r.lines.concat(C.lines); else C.lines = r.lines;
    if (before || !C.more) C.more = !!r.more;
    if (!before) C.more = !!r.more;
    draw();
    return true;
  }

  const working = () => C.lines.some((l) => l.working);

  function lineView(l) {
    const you = l.who === "you", out = [h("div", { class: you ? "say-me" : "say-it", title: D.when(l.time, true) }, you ? String(l.words || "") : D.fold(l.words))];      // row 252: code folded away
    if (l.undo != null) out[0].append(" ", undo(l.undo));
    if (l.working) out.push(h("div", { class: "say-it small" }, "Working on it."));
    if (l.failed) out.push(h("div", { class: "say-it" }, "This got no answer" + (l.why ? ": " + l.why : ".") + " ", D.onceButton("Send it again", async () => ((await send(l.words, l.card)) ? { ok: true } : { ok: false, why: C.said.textContent }), { cls: "sm", quiet: true, stay: true })));
    return out;
  }
  function undo(entry) {
    const b = h("button", { type: "button", class: "lnk", on: { click: async () => {
      b.disabled = true;
      const r = await desk.press("undo", { entry });
      b.replaceWith(h("span", { class: "small" }, r && r.undone === true ? "Undone." : "Not undone: " + D.why(r)));
    } } }, "Undo");
    return b;
  }

  function draw() {
    const stay = C.box.scrollHeight - C.box.scrollTop - C.box.clientHeight < 30;
    const shown = C.open ? C.lines : C.lines.slice(-SHOWN), earlier = C.open ? C.more : C.lines.length > SHOWN || C.more;
    C.box.replaceChildren(...[
      earlier ? D.button("Earlier", () => { if (!C.open) { C.open = true; draw(); } else load(C.lines[0].line); }, "quiet sm") : null,
      ...shown.flatMap(lineView), ...C.extra, ...C.lists.values()].filter(Boolean));
    C.box.hidden = !C.box.children.length;
    if (stay) C.box.scrollTop = C.box.scrollHeight;
  }

  // decision 250: what is open on the page, in a few plain words, goes with each message, so the chat always knows what you are looking at
  function view() {
    const say = (x, n) => { const s = String(x ? x.textContent : "").replace(/\s+/g, " ").trim(); return s.length > n ? s.slice(0, n - 3) + "..." : s; };
    const one = (root, sel) => (root ? root.querySelector(sel) : null), all = (root, sel) => (root ? [...root.querySelectorAll(sel)] : []);
    const inView = (x) => { const r = x.getBoundingClientRect(); return r.bottom > 0 && r.top < innerHeight; };
    const sec = String(D.section || ""), el = D.el || {}, out = ["Tab: " + (say(one(el.nav, ".on[data-sec]"), 40) || sec)];
    if (sec === "cards") {
      const open = one(el.cards, ".big .ctitle"), shown = all(el.cards, ".ctitle").filter(inView).map((t) => say(t, 80)).filter(Boolean).slice(0, 8);
      out.push(open ? "Open card: " + say(open, 120) : "No card is open");
      if (shown.length) out.push("Cards in view: " + shown.join("; "));
    } else if (sec === "settings") {
      const open = all(el.main, 'section h2 [aria-expanded="true"]').map((x) => say(x, 40)).filter(Boolean);
      out.push(open.length ? "Open in Settings: " + open.join("; ") : "Every Settings part is folded");
    } else if (sec.startsWith("addon:")) {
      const about = say(one(el.main, ".addonpage > p.small"), 240);
      out.push("Add-on: " + (say(one(el.main, ".sec-h h2"), 40) || sec.slice(6)) + (about ? ", " + about : ""));
    } else if (sec === "mail") {
      const open = all(el.main, "h2").find((x) => !x.closest("[hidden]") && !x.closest(".sec-h"));
      if (open) out.push("Open email: " + say(open, 120));
    } else if (sec === "texts") {
      const conv = one(el.main, ".box.on");
      if (conv) out.push("Conversation: " + say(conv, 60));
    }
    return out.join(". ").slice(0, 600);
  }
  function args(words, card) {
    let v = "";
    try { v = view(); } catch (e) { v = "Tab: " + String(D.section || ""); }          // never keeps a message back
    // row 269: the add-on whose section is open, so a change asked here opens its card here, and a rule made here is approved here (row 270)
    const addon = String(D.section || "").startsWith("addon:") ? String(D.section).slice(6) : null;
    return Object.assign(card != null && card !== "" ? { words, card, view: v } : { words, view: v }, addon ? { addon } : {});
  }

  async function send(words, card) {
    C.said.textContent = "";
    const r = await desk.press("chat", args(words, card));
    if (r && r.queued != null) { C.extra = []; await load(); return true; }
    const lost = !r || /^The (?:desk|assistant) (did not answer|gave an answer)/.test(r.why || "");
    const read = await load();
    if (lost && read && C.lines.some((l) => l.who === "you" && l.words === words && l.working)) return true;
    C.said.textContent = lost ? "Not known whether that reached your assistant. The assistant did not answer." : "That was not sent. " + D.why(r);
    return false;
  }

  // ---- a list that waits for one press (delete for good, remove a contact): each thing by name, then the button
  async function askList(c) {
    const yes = c.needs_press; if (!yes || C.lists.has(yes)) return;
    const items = [].concat(c.list || []), what = c.type === "contact_remove" ? "Remove from your contacts" : "Delete for good";
    const list = h("ul"), said = h("span", { class: "small", role: "status" }, "Reading the list.");
    const go = D.onceButton(what + " (" + items.length + ")", async () => {
      const r = await desk.press("act", { action: { type: c.type, items }, yes });
      if (r && r.done) { box.replaceChildren(r.line || "Done."); return r; }
      if (r && r.repeat) return r;
      said.textContent = "Not done, or not known: " + D.why(r) + " Ask again in the chat to get a new list.";
      return { ok: false, why: D.why(r) };
    }, { cls: "main", quiet: true });
    go.disabled = true;
    const box = h("div", { class: "say-it col" }, h("b", {}, what + "? This cannot be undone." ), list, h("div", { class: "row" }, go, D.button("Leave it", () => { C.lists.delete(yes); draw(); }), said));
    if (c.type === "contact_remove") box.firstChild.textContent = what + "?";
    C.lists.set(yes, box); draw();
    const people = c.type === "contact_remove" ? await desk.data("contacts", { name: "" }) : null;
    for (const i of items) {                       // one at a time, never a burst
      let name = "";
      if (people) { const p = (people.contacts || []).find((x) => String(x.id) === String(i)); name = p ? p.name || (p.emails || [])[0] : String(i); }
      else {
        const r = await desk.data("search", { message_id: i.message_id, mailbox: i.mailbox }), hd = r && (r.headers || [])[0];
        name = hd ? (hd.subject || "(no subject)") + ", from " + D.parseFrom(hd.from).name : "An email the search does not have";
        name += ", " + D.when(i.date, true) + ", " + i.mailbox;
      }
      list.append(h("li", {}, name));
    }
    said.textContent = ""; go.disabled = false;
  }

  async function drafts() {
    await D.loadDrafts();
    const n = (D.M.drafts || []).filter((d) => !d.card && !D.isText(d)).length;
    C.drafts.replaceChildren(...(n ? [h("span", {}, n === 1 ? "1 draft waits for you." : n + " drafts wait for you."), D.button("Open Drafts", () => D.openDrafts(), "sm")] : []));
    C.drafts.hidden = !n;
  }

  function heard(ch) {
    if (ch.again) { load(); drafts(); return; }
    if (ch.chat) load();
    if (ch.needs_press) askList(ch.needs_press);
    if (ch.draft !== undefined) {
      drafts().then(() => {                        // the draft the chat just made shows right here
        const d = ch.draft, now = d && (D.M.drafts || []).find((x) => String(x.id) === String(d.id));
        const at = C.extra.findIndex((n) => n.getAttribute("data-draft") === String(d && d.id));
        if (!now) { if (at >= 0) { C.extra.splice(at, 1, h("div", { class: "say-it" }, d.state === "sent" ? "Sent." : "This draft is no longer waiting.")); draw(); } return; }
        if (at < 0 && (d.card || !working())) return;
        const n = h("div", { "data-draft": String(d.id) }, D.draftView(now));
        if (at < 0) C.extra.push(n); else C.extra[at] = n;
        draw();
      });
    }
    if (ch.line && ch.undone === undefined && working()) {       // what was done while it works on your words
      C.extra.push(h("div", { class: "say-it" }, String(ch.line) + " ", ch.undo != null ? undo(ch.undo) : null)); draw();
    }
  }

  D.chat = {
    start(el) {
      C.box = h("div", { class: "chatlog", "aria-live": "polite", hidden: true });
      C.said = h("span", { class: "small", role: "status" });
      C.drafts = h("div", { class: "row small", hidden: true });
      const inp = h("input", { type: "text", autocomplete: "off", placeholder: "Ask me, or tell me what to do" });
      const go = h("button", { type: "submit", class: "btn main" }, "Send");
      const form = h("form", { class: "bar", on: { submit: async (e) => {
        e.preventDefault();
        const words = inp.value.trim(); if (!words || C.busy) return;
        C.busy = true; inp.value = ""; go.hidden = true;                                       // row 263: gone while it is being sent
        const ok = await send(words, D.section === "cards" ? D.cards.current() : null);          // "this card" is the card that is open
        C.busy = false; go.hidden = false;
        if (!ok && !inp.value) inp.value = words;
      } } }, h("label", { class: "grow" }, h("span", { class: "vh" }, "Talk to your assistant"), inp), go);
      el.append(h("h2", { class: "chat-h" }, "Talk to your assistant"), C.box, form, C.said, C.drafts);
      D.listeners.push(heard);
      load(); drafts();
    },
    args,                                             // what a message carries: the words, the open card, and what is open (decision 250)
  };
})();
