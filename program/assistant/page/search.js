// The search box: one search over mail, stored texts and add-ons' messages (the desk's index), shown by pages.
"use strict";
(function () {
  const S = { q: "", scope: {}, headers: [], next: null, loading: false };

  function item(hd) {
    if (hd.channel === "text") {
      const open = () => D.openText(hd.thread || hd.message_id);
      return h("div", { class: "mrow" }, h("a", { href: "#texts", on: { click: (e) => { e.preventDefault(); open(); } } }, D.avatar(hd.from),
        h("span", { class: "grow" }, h("b", {}, hd.from || "Text"), h("span", { class: "s" }, hd.subject || hd.body || "")),
        h("span", { class: "tag ch" }, "Text"), h("span", { class: "small" }, D.when(hd.date))));
    }
    if (String(hd.channel || "").startsWith("addition:")) {        // an add-on's message (decision 165): opens on that add-on's page
      const name = hd.channel.slice(9), go = () => D.sections["addon:" + name] ? D.go("addon:" + name) : D.note("That add-on is off or gone.", true);
      return h("div", { class: "mrow" }, h("a", { href: "#", on: { click: (e) => { e.preventDefault(); go(); } } }, D.avatar(hd.from),
        h("span", { class: "grow" }, h("b", {}, hd.from || name), h("span", { class: "s" }, hd.subject || "")),
        h("span", { class: "tag ch" }, name.replace(/-page$/, "").replace(/-/g, " ")), h("span", { class: "small" }, D.when(hd.date))));
    }
    return D.mailRow(hd, { open: (x) => D.openMail(x) });
  }

  async function run(more) {
    if (S.loading) return;
    S.loading = true;
    const a = { words: S.q, page: { n: D.PAGE }, ...S.scope };
    if (more && S.next != null) a.page.before = S.next;
    const r = await desk.data("search", a);
    S.loading = false;
    if (D.bad(r)) { S.box.replaceChildren(D.empty(D.why(r))); return; }
    S.headers = more ? S.headers.concat(r.headers || []) : (r.headers || []);
    S.next = r.next == null ? null : r.next;
    draw();
  }

  function draw() {
    const kids = [h("h3", {}, "Search: " + S.q), h("div", { class: "row" }, h("button", { type: "button", class: "btn quiet", on: { click: () => D.go(D.cameFrom || "mail") } }, "Back"))];
    if (!S.headers.length) kids.push(D.empty("Nothing found."));
    kids.push(...S.headers.map(item));
    if (S.next != null) kids.push(h("button", { type: "button", class: "btn", style: "align-self:center", on: { click: (e) => { e.target.disabled = true; run(true); } } }, "More"));
    S.box.replaceChildren(...kids);
  }

  // scope: {mailbox, channel} narrows it (the mail section's own box); the header box searches everything
  D.search = function (q, scope) {
    q = String(q || "").trim();
    if (!q) { D.note("Type what to look for."); return; }
    if (D.section !== "search") D.cameFrom = D.section;
    D.section = "search";
    for (const b of D.el.nav.children) b.classList.remove("on");
    D.note("");
    S.q = q; S.scope = scope && scope.mailbox ? { mailbox: scope.mailbox, channel: scope.channel } : (scope && scope.channel ? { channel: scope.channel } : {});
    S.box = h("div", { class: "glass col", style: "gap:10px" }, D.empty("Searching..."));
    D.el.cards.hidden = true;
    D.el.main.replaceChildren(S.box);
    run(false);
  };
  D.sections.search = { show() {}, changed() {} };
})();
