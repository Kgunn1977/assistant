// Calendar: one week as a list by day, the Today panel beside the cards, and New event (an event with guests becomes a draft with Send).
"use strict";
(function () {
  const DAY = 86400000, K = { from: null, box: null };
  const day0 = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const plus = (d, n) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n);
  const ms = (v) => (typeof v === "number" ? v : isNaN(Number(v)) ? Date.parse(v) : Number(v));
  const clock = (v) => new Date(ms(v)).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  const iso = (d) => d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");

  async function events(from, to, setting) {
    const pick = await desk.data("setting", { name: setting }), a = { date_from: from.getTime(), date_to: to.getTime() };
    if (Array.isArray(pick) && pick.length) a.calendars = pick;
    const r = await desk.data("events", a);
    if (D.bad(r) || !Array.isArray(r.events)) return { why: D.why(r) };
    const part = (r.errors || []).length ? "Some calendars could not be read." : "";
    return { part, events: r.events.slice().sort((x, y) => ms(x.start) - ms(y.start)) };
  }
  const on = (list, d) => list.filter((e) => ms(e.start) < plus(d, 1).getTime() && Math.max(ms(e.end) || 0, ms(e.start) + 1) > d.getTime());
  const line = (e) => h("li", { title: [e.location, e.description].filter(Boolean).join("\n").slice(0, 400) || null }, h("span", {}, e.all_day ? "All day" : clock(e.start)), h("div", {}, e.title || "(no title)", e.location ? h("div", { class: "small" }, e.location) : null));

  async function load() {
    const from = K.from, box = K.box, r = await events(from, plus(from, 7), "calendars_to_show");
    if (from !== K.from || box !== K.box) return;
    if (r.why) { box.replaceChildren(D.empty("The calendar could not be read. " + r.why)); return; }
    box.replaceChildren(...(r.part ? [h("p", { class: "small" }, r.part)] : []), ...[0, 1, 2, 3, 4, 5, 6].map((n) => {
      const d = plus(from, n), list = on(r.events, d);
      return h("section", { class: "glass today" }, h("h3", {}, d.toLocaleDateString([], { weekday: "long", month: "long", day: "numeric" })), list.length ? h("ul", {}, list.map(line)) : h("p", { class: "small" }, "Nothing."));
    }));
  }

  // a new event: no guests, saved at once with Undo; with guests, a draft that waits for Send
  async function form(place) {
    const r = await desk.data("calendars", {}), cals = (r && r.calendars || []).filter((c) => c.writable), set = await desk.data("setting", { name: "new_event_calendar" });
    if (!cals.length) { place.replaceChildren(h("p", {}, "There is no calendar you can write to. " + (D.bad(r) ? D.why(r) : ""))); return; }
    const f = (type, v) => { const i = h("input", { type }); i.value = v || ""; return i; }, title = f("text"), date = f("date", iso(new Date())), a = f("time", "09:00"), b = f("time", "10:00"), where = f("text"), guests = f("text"), all = h("input", { type: "checkbox" });
    const cal = h("select", {}, cals.some((c) => c.id === set) ? null : h("option", { value: "" }, "Pick one"), cals.map((c) => h("option", { value: c.id, selected: c.id === set }, c.name))), note = h("div", { role: "status" });
    const go = D.button("Save", async () => {
      const at = (t) => new Date(date.value + "T" + t).getTime(), start = all.checked ? at("00:00") : at(a.value), end = all.checked ? plus(new Date(start), 1).getTime() : at(b.value);
      if (!title.value.trim() || !date.value || isNaN(start) || isNaN(end) || !cal.value) { note.textContent = "It needs a title, a day, times and a calendar."; return; }
      if (end <= start) { note.textContent = "The end is not after the start."; return; }
      go.disabled = true;
      const id = crypto.randomUUID(), event = { id, title: title.value.trim(), start, end, all_day: all.checked, location: where.value.trim() }, who = guests.value.split(/[;,]/).map((x) => x.trim()).filter(Boolean);
      if (who.length) {
        const d = await desk.press("draft", { draft: { kind: "event", calendar: cal.value, event: { ...event, guests: who } } });
        if (!d || D.bad(d) || d.drafted == null || d.drafted === false) { go.disabled = false; D.noDraft(note, d); return; }
        await D.loadDrafts(); const x = D.M.drafts.find((y) => String(y.id) === String(d.drafted));
        note.replaceChildren(h("p", {}, "Not saved and not sent yet. Send puts it on the calendar and invites " + who.join(", ") + "."), ...(x ? [D.draftView(x, () => note.replaceChildren("See Drafts in Mail for how it ended."))] : [D.button("Open Drafts", () => D.openDrafts())]));
        return;
      }
      const s = await desk.press("act", { action: { type: "event_add", items: [id], calendar: cal.value, event } });
      if (!(s && s.done)) { go.disabled = false; note.textContent = "Not saved, or not known: " + ((s && (s.why || s.ask)) || D.why(s)); return; }
      place.replaceChildren(s.line || "Saved.", " ", s.undo != null ? D.button("Undo", async (e) => { e.target.disabled = true; const u = await desk.press("undo", { entry: s.undo }); place.replaceChildren(u && u.undone === true ? "Undone." : "Not undone: " + D.why(u)); load(); }, "sm") : "");
      load();
    }, "main");
    const lab = (t, i, c) => h("label", { class: c || null }, t, i);
    place.replaceChildren(h("div", { class: "glass col" }, h("div", { class: "form" }, lab("Title", title), lab("Day", date), lab("From", a), lab("To", b), lab("All day", all, "tick"), lab("Place", where), lab("Calendar", cal), lab("Guests (email addresses), if any", guests)),
      h("div", { class: "row" }, go, D.button("Close", () => place.replaceChildren())), note));
  }

  const today = day0;
  D.sections.calendar = {
    show(el) {
      K.from = today(new Date()); K.box = h("div", { class: "col" }, D.empty("Reading your calendar."));
      const place = h("div"), move = (n) => { K.from = plus(K.from, n); K.box.replaceChildren(D.empty("Reading your calendar.")); load(); };
      D.frame(el, "Calendar", h("div", { class: "row" }, D.button("Earlier", () => move(-7)), D.button("Today", () => { K.from = today(new Date()); load(); }), D.button("Later", () => move(7)), D.button("New event", () => form(place), "own")), place, K.box);
      load();
    },
    changed(all) { if (all.some((c) => c.line || c.again)) load(); },
  };

  // the Today panel, beside the cards: read when the cards are shown and after a change to the calendar
  D.today = async function (el) {
    const d = today(new Date()), r = await events(d, plus(d, 1), "calendars_in_today");
    el.replaceChildren(h("h2", {}, "Today"), r.why ? h("p", { class: "small" }, "The calendar could not be read. " + r.why) : on(r.events, d).length ? h("ul", {}, on(r.events, d).map(line)) : h("p", { class: "small" }, "Nothing on your calendar." + (r.part ? " " + r.part : "")));
  };
})();
