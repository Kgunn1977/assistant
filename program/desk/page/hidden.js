// Hidden: what was hidden, a day at a time, with why. "I should have seen this" takes the hide entry off and makes a card.
"use strict";
(function () {
  const H = { day: null, box: null };
  const iso = (d) => d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");      // his own day, not UTC's

  function row(m) {
    const said = h("span", { class: "small", role: "status" }), text = m.channel === "text";
    const b = D.button("I should have seen this", async () => {
      b.disabled = true;
      const r = await desk.press("hide", { remove: m.why });          // first the hide list is put right, then it becomes a card
      if (!(r && r.removed)) { said.textContent = "The hide list was not changed: " + D.why(r) + " "; if (!/not there any more/.test(D.why(r))) { b.disabled = false; return; } }
      else said.textContent = "Mail like this is not hidden any more. ";
      const c = await desk.press("open_card", text ? { channel: "text", message_id: m.message_id, thread: m.thread } : { mailbox: m.mailbox, message_id: m.message_id, date: m.date });
      if (D.bad(c) || c.card == null) { said.append("No card was made: " + D.why(c)); b.disabled = false; return; }
      b.remove(); said.append(D.button("Show the card", () => D.openCard(c.card), "sm"));
    }, "", "Stops hiding mail like this and makes a card from it.");
    const open = (e) => { e.preventDefault(); if (text) D.openText(m.thread); else D.openMail({ mailbox: m.mailbox, message_id: m.message_id, date: Date.parse(m.date) || m.date, from: m.from_key, subject: m.subject }); };
    return h("div", { class: "mrow wrap" }, h("a", { href: "#", on: { click: open } }, D.avatar(m.from_key), h("span", { class: "grow" }, h("b", {}, D.parseFrom(m.from_key).name),
      h("span", { class: "s" }, m.subject || (m.body || "").slice(0, 80) || "(no subject)"), h("span", { class: "s" }, "Why: " + (m.why || "not recorded"))), h("span", { class: "small" }, D.when(m.date))), b, said);
  }

  async function load() {
    const day = H.day, box = H.box, r = await desk.data("hidden", { day: iso(day) });
    if (H.day !== day || H.box !== box) return;
    if (!Array.isArray(r)) { box.replaceChildren(D.empty(D.why(r))); return; }
    const key = JSON.stringify(r.map((m) => m.id)); if (box.dataset.key === key) return;
    box.dataset.key = key;
    box.replaceChildren(...(r.length ? r.slice().reverse().map(row) : [D.empty("Nothing was hidden on this day.")]));
  }
  function to(n) {
    H.day = new Date(H.day.getFullYear(), H.day.getMonth(), H.day.getDate() + n);
    H.title.textContent = iso(H.day) === iso(new Date()) ? "Today" : H.day.toLocaleDateString([], { weekday: "long", month: "long", day: "numeric" });
    H.next.disabled = iso(H.day) >= iso(new Date());
    delete H.box.dataset.key; H.box.replaceChildren(D.empty("Reading it."));
    load();
  }

  D.sections.hidden = {
    show(el) {
      H.day = new Date(); H.box = h("div", { class: "col" }); H.title = h("h3", {});
      H.next = D.button("Later day", () => to(1));
      D.frame(el, "Hidden", h("p", { class: "small" }, "Hidden mail and texts stay where they are. They only get no card. The hide list is in Settings."),
        h("div", { class: "row" }, D.button("Earlier day", () => to(-1)), H.next, H.title), H.box);
      to(0);
    },
    changed() { load(); },
  };
})();
