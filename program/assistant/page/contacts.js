// Contacts: everyone, or a name, each person the assistant added marked so; a press starts an email to that person. Changes are asked for in the chat.
"use strict";
(function () {
  let box = null, no = 0;
  // the people found, each as a row with Email; given box, drawn there (a card's contact view, decision 183) instead of the tab's own list
  async function find(name, into) {
    const mine = into ? 0 : ++no, at = into || box, r = await desk.data("contacts", { name });
    if (!into && (mine !== no || at !== box)) return;
    if (D.bad(r) || !Array.isArray(r.contacts)) { at.replaceChildren(D.empty("Your contacts could not be read. " + D.why(r))); return; }
    const all = r.contacts, draw = (n) => at.replaceChildren(...(all.length ? all.slice(0, n).map((c) => h("div", { class: "mrow wrap" }, D.avatar(c.name || (c.emails || [])[0]),
      h("span", { class: "grow" }, h("b", {}, c.name || "(no name)"), h("span", { class: "s" }, [...(c.emails || []), ...(c.phones || [])].join(", ") || "No address or number"), c.added ? h("span", { class: "s" }, "Added by the assistant") : null),
      (c.emails || []).length ? D.button("Email", () => { D.go("mail"); setTimeout(() => D.mailCompose({ kind: "email", to: c.emails[0] }), 0); }) : null)) : [D.empty("No one found.")]),
      ...(all.length > n ? [D.button("More", () => draw(n + 100))] : []));
    draw(into ? 5 : 100);
  }
  D.contactFind = (into, name) => { into.replaceChildren(D.empty("Reading your contacts.")); return find(name, into); };
  D.sections.contacts = {
    show(el) {
      const q = h("input", { type: "search", placeholder: "Find a name" });
      box = h("div", { class: "col" }, D.empty("Reading your contacts."));
      D.frame(el, "Contacts", h("form", { class: "row", on: { submit: (e) => { e.preventDefault(); find(q.value.trim()); } } }, h("label", { class: "grow" }, h("span", { class: "vh" }, "Find a name"), q), h("button", { type: "submit", class: "btn" }, "Find")),
        h("p", { class: "small" }, "People you write to or hear from are added by themselves, never anyone hidden. Settings, Contacts says where they go. To change someone, ask in the chat above."), box);
      find("");
    },
  };
})();
