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
  // an event's line; given open, a click or Enter opens its panel
  const line = (e, open) => h("li", open ? { class: "calev", tabindex: "0", role: "button", on: { click: () => open(e), keydown: (k) => { if (k.key === "Enter" || k.key === " ") { k.preventDefault(); open(e); } } } } : { title: [e.location, e.description].filter(Boolean).join("\n").slice(0, 400) || null },
    h("span", {}, e.all_day ? "All day" : clock(e.start)), h("div", {}, e.title || "(no title)", e.location ? h("div", { class: "small" }, e.location) : null));

  // the span the view shows: one day, seven days from the day, or the day's whole month
  function span() {
    if (K.view === "month") { const a = new Date(K.from.getFullYear(), K.from.getMonth(), 1); return [a, new Date(a.getFullYear(), a.getMonth() + 1, 1)]; }
    return [K.from, plus(K.from, K.view === "day" ? 1 : 7)];
  }
  const ANSWER = { accepted: "accepted", declined: "declined", tentative: "maybe", "needs-action": "no answer yet" };
  // the event's own panel: what the events read gives, with any web link in its notes clickable; Close takes it away
  function panel(e) {
    const cal = K.cals.find((c) => c.id === e.calendar), s = new Date(ms(e.start)), end = new Date(ms(e.end) || ms(e.start));
    const date = (d) => d.toLocaleDateString([], { weekday: "long", month: "long", day: "numeric", year: "numeric" });
    const when = e.all_day ? date(s) + (plus(day0(s), 1) < day0(end) ? " to " + date(plus(day0(end), -1)) : "") + ", all day" : date(s) + ", " + clock(e.start) + " to " + (day0(s).getTime() === day0(end).getTime() ? "" : date(end) + ", ") + clock(end.getTime());
    const guests = (e.attendees || []).map((a) => (a.name || a.email || "") + (a.status ? " (" + (ANSWER[String(a.status).toLowerCase()] || String(a.status).toLowerCase()) + ")" : "")).filter(Boolean).join(", ");
    const notes = String(e.description || "").trim().split(/(https?:\/\/[^\s<>"']+)/).map((p, i) => (i % 2 ? h("a", { href: p, target: "_blank", rel: "noopener noreferrer" }, p) : p));
    const fact = (lab, v) => (v ? h("div", { class: "fact" }, h("span", { class: "lab" }, lab), h("span", {}, v)) : null);
    K.panel.replaceChildren(h("section", { class: "glass evpanel", role: "dialog", "aria-label": e.title || "Event" }, h("h3", {}, e.title || "(no title)"),
      fact("When", when), fact("Calendar", cal ? cal.name : e.calendar), fact("Place", e.location), fact("Organizer", e.organizer), fact("Guests", guests),
      fact("Repeats", e.repeats === true ? "Yes" : typeof e.repeats === "string" ? e.repeats : ""), e.description && String(e.description).trim() ? h("p", { class: "evnotes" }, notes) : null,
      h("div", { class: "row" }, D.button("Close", () => K.panel.replaceChildren()))));
  }

  async function load() {
    const [from, to] = span(), box = K.box, view = K.view, at = K.from, r = await events(from, to, "calendars_to_show");
    if (at !== K.from || view !== K.view || box !== K.box) return;
    if (r.why) { box.replaceChildren(D.empty("The calendar could not be read. " + r.why)); return; }
    const days = []; for (let d = from; d < to; d = plus(d, 1)) days.push(d);
    const head = h("p", { class: "calspan" }, view === "month" ? from.toLocaleDateString([], { month: "long", year: "numeric" }) : view === "day" ? from.toLocaleDateString([], { weekday: "long", month: "long", day: "numeric", year: "numeric" }) : from.toLocaleDateString([], { month: "long", day: "numeric" }) + " to " + plus(to, -1).toLocaleDateString([], { month: "long", day: "numeric", year: "numeric" }));
    const today = day0(new Date()).getTime();
    if (view === "month") {
      const blank = (from.getDay() + 6) % 7;
      box.replaceChildren(head, ...(r.part ? [h("p", { class: "small" }, r.part)] : []), h("div", { class: "calmonth" }, ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map((w) => h("div", { class: "calwd small" }, w)),
        Array.from({ length: blank }, () => h("div", { class: "calblank" })),
        days.map((d) => { const list = on(r.events, d); return h("div", { class: "glass calday" + (d.getTime() === today ? " now" : ""), "data-day": iso(d) }, h("h3", {}, String(d.getDate())), list.length ? h("ul", {}, list.map((e) => line(e, panel))) : null); })));
      return;
    }
    box.replaceChildren(head, ...(r.part ? [h("p", { class: "small" }, r.part)] : []), ...days.map((d) => {
      const list = on(r.events, d);
      return h("section", { class: "glass today", "data-day": iso(d) }, h("h3", {}, d.toLocaleDateString([], { weekday: "long", month: "long", day: "numeric" })), list.length ? h("ul", {}, list.map((e) => line(e, panel))) : h("p", { class: "small" }, "Nothing."));
    }));
  }

  // a tick box per calendar, in its name; ticking writes calendars_to_show, as Settings does (none saved means all; one stays on)
  async function filters(el) {
    const [r, v] = await Promise.all([desk.data("calendars", {}), desk.data("setting", { name: "calendars_to_show" })]);
    if (D.bad(r) || !Array.isArray(r.calendars)) { el.replaceChildren(h("p", { class: "small" }, "Your calendars could not be read. " + D.why(r))); return; }
    K.cals = r.calendars; const live = r.calendars.filter((c) => !c.disabled), pick = Array.isArray(v) ? v : [], said = h("span", { class: "small", role: "status" });
    const boxes = live.map((c) => { const i = h("input", { type: "checkbox" }); i.checked = !pick.length || pick.includes(c.id); i.value = c.id; i.onchange = async () => {
      const keep = boxes.filter((b) => b.checked).map((b) => b.value);
      if (!keep.length) { i.checked = true; said.textContent = "At least one stays on."; return; }
      said.textContent = "";
      const s = await desk.press("setting", { name: "calendars_to_show", value: keep.length === boxes.length ? [] : keep });
      if (!(s && s.saved)) { i.checked = !i.checked; said.textContent = "Not saved: " + D.why(s); return; }
      load();
    }; return i; });
    el.replaceChildren(...boxes.map((b, n) => h("label", { class: "tick" }, b, live[n].name)), said);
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
      K.from = today(new Date()); K.view = "week"; K.box = h("div", { class: "col" }, D.empty("Reading your calendar.")); K.panel = h("div");
      const place = h("div"), ticks = h("div", { class: "row calf", "aria-label": "Calendars shown" }, h("span", { class: "small" }, "Reading your calendars."));
      const views = { day: "Day", week: "Week", month: "Month" }, vb = {};
      const mark = () => Object.keys(vb).forEach((k) => { vb[k].classList.toggle("on", k === K.view); vb[k].setAttribute("aria-pressed", String(k === K.view)); });
      const redraw = () => { K.panel.replaceChildren(); K.box.replaceChildren(D.empty("Reading your calendar.")); mark(); load(); };
      const move = (n) => { K.from = K.view === "month" ? new Date(K.from.getFullYear(), K.from.getMonth() + n, 1) : plus(K.from, n * (K.view === "day" ? 1 : 7)); redraw(); };
      Object.keys(views).forEach((k) => { vb[k] = D.button(views[k], () => { if (K.view === "month" && k !== "month") K.from = today(new Date()); K.view = k; redraw(); }); });
      D.frame(el, "Calendar", ticks, h("div", { class: "row" }, Object.values(vb), D.button("Back", () => move(-1)), D.button("Today", () => { K.from = today(new Date()); redraw(); }), D.button("Next", () => move(1)), D.button("New event", () => form(place), "own")), place, K.panel, K.box);
      mark(); filters(ticks); load();
    },
    changed(all) { if (all.some((c) => c.line || c.again || c.mail_link)) load(); },
  };

  // decision 183: a calendar day or the week from a day, drawn on a card as the Calendar tab's list by day draws it, each event opening its panel there
  D.calendarSpan = async function (box, date, n) {
    const from = day0(new Date(date + "T12:00")), panelBox = h("div");
    box.replaceChildren(D.empty("Reading your calendar."));
    if (isNaN(from)) { box.replaceChildren(D.empty("That day could not be read.")); return; }
    const r = await events(from, plus(from, n), "calendars_to_show");
    if (r.why) { box.replaceChildren(D.empty("The calendar could not be read. " + r.why)); return; }
    const open = (e) => { const was = K.panel; K.panel = panelBox; if (!K.cals) K.cals = []; panel(e); K.panel = was; };
    const days = []; for (let d = from; d < plus(from, n); d = plus(d, 1)) days.push(d);
    box.replaceChildren(...(r.part ? [h("p", { class: "small" }, r.part)] : []), panelBox, ...days.map((d) => {
      const list = on(r.events, d);
      return h("section", { class: "today", "data-day": iso(d) }, h("h3", {}, d.toLocaleDateString([], { weekday: "long", month: "long", day: "numeric" })), list.length ? h("ul", {}, list.map((e) => line(e, open))) : h("p", { class: "small" }, "Nothing."));
    }));
  };

  // the Today panel, beside the cards: read when the cards are shown and after a change to the calendar
  D.today = async function (el) {
    const d = today(new Date()), r = await events(d, plus(d, 1), "calendars_in_today");
    el.replaceChildren(h("h2", {}, "Today"), r.why ? h("p", { class: "small" }, "The calendar could not be read. " + r.why) : on(r.events, d).length ? h("ul", {}, on(r.events, d).map(line)) : h("p", { class: "small" }, "Nothing on your calendar." + (r.part ? " " + r.part : "")));
  };
})();
