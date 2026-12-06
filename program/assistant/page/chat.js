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
    const you = l.who === "you", out = [h("div", { class: you ? "say-me" : "say-it", title: D.when(l.time, true) }, String(l.words || ""))];
    if (l.undo != null) out[0].append(" ", undo(l.undo));
    if (l.working) out.push(h("div", { class: "say-it small" }, "Working on it."));
    if (l.failed) out.push(h("div", { class: "say-it" }, "This got no answer" + (l.why ? ": " + l.why : ".") + " ", D.button("Send it again", (e) => { e.target.disabled = true; send(l.words, l.card); }, "sm")));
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

  async function send(words, card) {
    C.said.textContent = "";
    const r = await desk.press("chat", card != null && card !== "" ? { words, card } : { words });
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
    const go = D.button(what + " (" + items.length + ")", async () => {
      go.disabled = true;
      const r = await desk.press("act", { action: { type: c.type, items }, yes });
      if (r && r.done) { box.replaceChildren(r.line || "Done."); return; }
      said.textContent = "Not done, or not known: " + D.why(r) + " Ask again in the chat to get a new list.";
    }, "main");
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
      const form = h("form", { class: "bar", on: { submit: async (e) => {
        e.preventDefault();
        const words = inp.value.trim(); if (!words || C.busy) return;
        C.busy = true; inp.value = "";
        const ok = await send(words, D.section === "cards" ? D.cards.current() : null);          // "this card" is the card that is open
        C.busy = false;
        if (!ok && !inp.value) inp.value = words;
      } } }, h("label", { class: "grow" }, h("span", { class: "vh" }, "Talk to your assistant"), inp), h("button", { type: "submit", class: "btn main" }, "Send"));
      el.append(h("h2", { class: "chat-h" }, "Talk to your assistant"), C.box, form, C.said, C.drafts);
      D.listeners.push(heard);
      load(); drafts();
    },
    say(words) { return send(words, null); },         // words a button of the page sends as yours (Settings' Add an add-on)
  };
})();
