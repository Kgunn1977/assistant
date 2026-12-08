// Settings: each choice is saved by itself when you change it, and says so only when the desk has saved it.
"use strict";
(function () {
  const G = { box: null };
  const get = async (n) => { const v = await desk.data("setting", { name: n }); return v && typeof v === "object" && v.ok === false ? undefined : v; };

  function row(title, about, ...v) { return h("div", { class: "set", "data-name": title }, h("span", { class: "n" }, title), h("div", { class: "v" }, v, about ? h("p", { class: "small" }, about) : null)); }
  // decision 175: a row that holds a list that can grow long: its name on top, the list folded shut until its name is pressed, as the sections fold
  function listRow(title, about, ...v) {
    const body = h("div", { class: "v", hidden: true }, v, about ? h("p", { class: "small" }, about) : null);
    const head = h("button", { type: "button", class: "foldhead n", "aria-expanded": "false" }, title);
    head.addEventListener("click", () => { body.hidden = !body.hidden; head.setAttribute("aria-expanded", String(!body.hidden)); });
    return h("div", { class: "set listrow", "data-name": title }, head, body);
  }
  function status() { return h("span", { class: "small", role: "status" }); }
  // decision 178: the notes the chat carries from one session to the next, cleared after a second press that says what it does
  function clearNotes() {
    const said = status(), box = h("span", { class: "row" });
    const ask = () => box.replaceChildren(h("span", {}, "Clear the notes your assistant carries between chat sessions? This cannot be undone. "),
      D.onceButton("Clear them", async () => { const r = await desk.press("clear_notes", {}); box.replaceChildren(first, said); said.textContent = r && r.notes === "" ? "The notes are cleared." : "Not cleared: " + D.why(r); return r; }, { cls: "sm", quiet: true }),
      D.button("Keep them", () => box.replaceChildren(first, said), "sm"));
    const first = D.button("Clear notes", ask);
    box.append(first, said);
    return box;
  }
  async function save(name, value, said, word) {
    said.textContent = "Saving.";
    const r = await desk.press("setting", { name, value });
    const ok = !!(r && r.saved); said.textContent = ok ? word || "Saved." : "Not saved: " + D.why(r);
    if (ok && name in D.settings) D.settings[name] = r.value;
    return ok;
  }
  function tick(title, about, name, v, onWords) {
    const said = status(), i = h("input", { type: "checkbox" }); i.checked = v === true; i.disabled = v === undefined;
    if (v === undefined) said.textContent = "This could not be read.";
    i.onchange = async () => { const want = i.checked; if (!(await save(name, want, said, want ? "On." : onWords || "Off."))) i.checked = !want; };
    return row(title, about, h("label", { class: "tick" }, i, "On"), said);
  }
  // a list typed in one box: lines, commas or semicolons between items; spaces split too, except inside a phone number ("208 555 1234" stays whole)
  const listOf = (t) => t.split(/[\n,;]+/).map((s) => s.trim()).filter(Boolean)
    .flatMap((s) => /^\+?[\d\s().-]+$/.test(s) && s.replace(/\D/g, "").length >= 10 ? [s] : s.split(/\s+/)).filter(Boolean);
  // text, a list (one to a line) or a whole number
  function field(title, about, name, v, kind) {
    const said = status(), i = kind === "text" || kind === "number" ? h("input", { type: "text" }) : h("textarea", { rows: 3, class: "short" });
    if (v === undefined) { said.textContent = "This could not be read."; i.disabled = true; } else i.value = Array.isArray(v) ? v.join("\n") : kind === "number" && v !== "" ? Number(v).toLocaleString("en-US") : v;
    i.onchange = () => {
      let x = i.value.trim();
      if (kind === "list") x = listOf(x);
      if (kind === "number") { x = Number(x.replace(/[, ]/g, "")); if (!Number.isInteger(x)) { said.textContent = "Not saved: it needs a whole number."; return; } }
      save(name, x, said);
    };
    return row(title, about, h("label", {}, h("span", { class: "vh" }, title), i), said);
  }

  // the areas of your life: each with its role, people, notes and email addresses; saved together with Save areas
  const peopleText = (p) => (p || []).map((x) => x.name + (x.address && x.address !== x.name ? " <" + x.address + ">" : "")).join(", ");
  const peopleOf = (t) => t.split(/\s*[,;\n]\s*/).map((s) => s.trim()).filter(Boolean).map((s) => {
    const m = s.match(/^(.*?)\s*<\s*([^<>\s]+)\s*>$/); if (m) return { name: m[1].trim() || m[2], address: m[2].toLowerCase() };
    if (/^\+?[\d\s().-]+$/.test(s) && s.replace(/\D/g, "").length >= 10) return { name: s, address: s };
    return /^[^@\s]+@[^@\s]+\.[a-z]{2,}$/i.test(s) ? { name: s, address: s.toLowerCase() } : { name: s, address: "" };
  });
  function areasEditor(v) {
    const box = h("div", { class: "col", style: "gap:12px" }), said = status(), rows = [];
    if (v === undefined) return row("Your areas", "", "This could not be read.");
    const input = (label, value, long) => { const i = long ? h("textarea", { rows: 2, class: "short" }) : h("input", { type: "text" }); i.value = value || ""; return [h("label", { class: "small" }, label, i), i]; };
    function add(a) {
      const [ln, n] = input("Name", a.name), [lr, r] = input("Your role", a.role), [lp, p] = input("People you work closely with, as Name <email address or phone number>, commas between", peopleText(a.people), true),
        [lo, o] = input("Anything else to know", a.notes, true), [lm, m] = input("Its email addresses, a space between", (a.mailboxes || []).join(" "));
      const one = h("div", { class: "sunk col", style: "gap:6px" }, ln, lr, lp, lo, lm);
      const it = { one, get: () => ({ name: n.value.trim(), role: r.value.trim(), people: peopleOf(p.value), notes: o.value.trim(), mailboxes: m.value.split(/[\s,;]+/).filter(Boolean) }) };
      one.append(D.button("Take this area out", () => { rows.splice(rows.indexOf(it), 1); one.remove(); }, "sm"));
      rows.push(it); box.append(one);
    }
    (v || []).forEach(add);
    return row("Your areas", "Each email and task goes in one of these. Your role in each tells me what needs you and what is someone else's.", box,
      h("div", { class: "row" }, D.button("Add an area", () => add({}), "sm"), D.button("Save areas", () => save("areas", rows.map((x) => x.get()).filter((x) => x.name), said)), said));
  }

  async function hideList(el) {
    const r = await desk.data("hide_list", {});
    if (D.bad(r) || !Array.isArray(r.entries)) { el.replaceChildren(h("p", {}, "The hide list could not be read. " + D.why(r))); return; }
    const draw = (n) => el.replaceChildren(...(r.entries.length ? r.entries.slice(0, n).map((e) => {
      const said = status(), b = D.button("Take back", async () => {
        b.disabled = true;
        const x = await desk.press("hide", { remove: e.entry });
        if (x && x.removed) b.replaceWith("Taken back."); else { b.disabled = false; said.textContent = "Not taken back: " + D.why(x); }
      }, "sm");
      return h("div", { class: "row hideline" }, h("span", { class: "grow" }, e.sender + (e.words ? ", subject with \"" + e.words + "\"" : ", everything"), h("span", { class: "small" }, e.why === "spam" ? " (marked as spam)" : "")), b, said);
    }) : [h("p", { class: "small" }, "Nothing is hidden.")]), ...(r.entries.length > n ? [D.button("More", () => draw(n + 100), "sm")] : []));
    draw(50);
  }

  async function calendars(el) {
    const [r, set, show, today] = await Promise.all([desk.data("calendars", {}), get("new_event_calendar"), get("calendars_to_show"), get("calendars_in_today")]);
    if (D.bad(r) || !Array.isArray(r.calendars)) { el.replaceChildren(h("p", {}, "Your calendars could not be read. " + D.why(r))); return; }
    const said = status(), w = r.calendars.filter((c) => c.writable), live = r.calendars.filter((c) => !c.disabled);
    const pick = h("select", { on: { change: () => save("new_event_calendar", pick.value, said) } }, w.some((c) => c.id === set) ? null : h("option", { value: "" }, "Pick one"), w.map((c) => h("option", { value: c.id, selected: c.id === set }, c.name)));
    const list = (name, v, words) => {                     // none saved means all
      const boxes = live.map((c) => { const i = h("input", { type: "checkbox" }); i.checked = !v || !v.length || v.includes(c.id); i.value = c.id; i.onchange = async () => {
        const on = boxes.filter((b) => b.checked).map((b) => b.value);
        if (!on.length) { i.checked = true; said2.textContent = "At least one stays on."; return; }
        if (!(await save(name, on.length === boxes.length ? [] : on, said2))) i.checked = !i.checked;
      }; return i; }), said2 = status();
      return listRow(words, "", boxes.map((b, n) => h("label", { class: "tick" }, b, live[n].name)), said2);
    };
    el.replaceChildren(row("New events go on", "", w.length ? pick : "There is no calendar you can write to.", said), list("calendars_to_show", show, "Show in Calendar"), list("calendars_in_today", today, "Show in Today"));
  }

  // where people added by themselves go: only in the assistant, or one of his Google-synced address books, listed by its account's address
  async function contactsGoTo(el) {
    const [r, now] = await Promise.all([desk.data("contact_books", {}), get("contacts_go_to")]);
    const books = !D.bad(r) && r && Array.isArray(r.books) ? r.books : [], said = status();
    if (now === undefined) { el.replaceChildren(row("Where people added by themselves go", "", "This could not be read.")); return; }
    const pick = h("select", { "aria-label": "Where people added by themselves go", on: { change: () => save("contacts_go_to", pick.value, said) } },
      h("option", { value: "assistant", selected: now === "assistant" }, "Only in the assistant"),
      books.map((b) => h("option", { value: "book:" + b.id, selected: now === "book:" + b.id }, b.account || b.name || b.id)),
      now !== "assistant" && !books.some((b) => now === "book:" + b.id) ? h("option", { value: now, selected: true }, "A Google book not found now (kept only in the assistant)") : null);
    if (D.bad(r)) said.textContent = "Your Google address books could not be read. " + D.why(r);
    el.replaceChildren(row("Where people added by themselves go", "People you write to or hear from are added by themselves, never anyone hidden. Changing this moves no one already added.", pick, said));
  }

  function password() {
    const f = (l) => h("input", { type: "password", autocomplete: "new-password", placeholder: l, "aria-label": l }), a = f("The password now"), b = f("The new one, at least 8 letters"), c = f("The new one again"), said = status();
    const go = D.button("Change password", async () => {
      if (b.value !== c.value) { said.textContent = "The two new ones are not the same."; return; }
      go.disabled = true; const r = await desk.press("password", { old: a.value, new: b.value }); go.disabled = false;
      if (r && r.saved) { a.value = b.value = c.value = ""; said.textContent = "Changed. Other phones and computers stay signed in until you press Sign out everywhere."; } else said.textContent = "Not changed: " + D.why(r);
    });
    return row("Password", "", a, b, c, go, said);
  }

  async function alertsOn(said) {
    if (!("serviceWorker" in navigator) || !("PushManager" in window)) { said.textContent = "This browser has no alerts. On an Android phone, use Chrome."; return; }
    const k = await desk.data("push_key", {});
    if (D.bad(k) || !k.key) { said.textContent = "Phone alerts are not ready on the assistant yet" + (D.bad(k) ? ": " + D.why(k) : "."); return; }
    try {
      const raw = atob(k.key.replace(/-/g, "+").replace(/_/g, "/")), key = Uint8Array.from(raw, (c) => c.charCodeAt(0));
      const reg = await navigator.serviceWorker.register("/sw.js"); await navigator.serviceWorker.ready;
      const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
      const r = await desk.press("notifications", { address: sub.toJSON() });
      if (!(r && r.on)) { said.textContent = "Not turned on: " + D.why(r); return; }
      const s = await desk.press("setting", { name: "phone_alerts", value: true });
      said.textContent = s && s.saved ? "On for this phone or browser." : "Not turned on: " + D.why(s);
    } catch (e) { said.textContent = "Not turned on: " + (e.name === "NotAllowedError" ? "this browser is set to allow no alerts from this page." : e.message); }
  }

  async function show(el) {
    const box = G.box = h("div", { class: "sets" }, D.empty("Reading your settings."));
    D.frame(el, "Settings", box);
    const names = ["first_name", "last_name", "areas", "about_me", "email_domains", "priority_senders", "load_email_pictures", "mark_read_when_opened", "sending_on", "rule_send_cap", "card_button", "look_back_days", "report_back",
      "checking", "daily_session", "daily_ai_limit", "ai_model", "phone_alerts", "quiet_hours"], v = {};
    const got = await Promise.all(names.map(get)); names.forEach((n, i) => { v[n] = got[i]; });
    if (G.box !== box) return;
    G.heads = {};
    const sec = (t, ...k) => fold(t, k), forms = h("div", {}, "Reading the card formats."), hide = h("div", {}, "Reading the hide list."), cals = h("div", {}, "Reading your calendars."), adds = h("div", {}, "Reading your add-ons."), tks = h("div", {}, "Reading your scheduled tasks."), cons = h("div", {}, "Reading your address books."), book = h("div", {}, "Reading the rules."), al = status(), st = status(), up = status(), cn = status(), ns = status();
    const ver = h("div", {}, "Reading the version."), logBox = h("div", { class: "col", style: "gap:10px;display:none" });
    const mirror = (id, label) => { const from = document.getElementById(id), s = from.cloneNode(true); s.removeAttribute("id"); s.value = from.value; s.onchange = () => { from.value = s.value; from.dispatchEvent(new Event("change")); }; return row(label, "", s); };
    // row 263: gone at its press; back once the assistant has answered, with what came of it beside it
    const job = (face, kind, said, good, done) => D.onceButton(face, async () => { said.textContent = ""; const r = await desk.press(kind, {}); if (r && r.repeat) return r; said.textContent = good(r) ? done : "Not done: " + D.why(r); if (good(r) && (kind === "update" || kind === "restore")) comeBack(said); return good(r) ? r : { ok: false, why: D.why(r) }; }, { quiet: true });
    // after an update or a put-back the assistant restarts: wait for it to go away and answer again, then load the page afresh
    const comeBack = (said) => {
      const until = Date.now() + 180000; let gone = false;
      const look = async () => {
        let up = false;
        try { up = (await fetch("/sw.js", { cache: "no-store" })).ok; } catch (_) { up = false; }
        if (!up) gone = true;
        if (gone && up) return location.reload();
        if (Date.now() > until) { said.textContent = "Please reload this page."; return; }
        setTimeout(look, 2000);
      };
      setTimeout(look, 2000);
    };
    box.replaceChildren(
      h("div", { class: "col", style: "gap:16px" },
        sec("You", field("First name", "", "first_name", v.first_name, "text"), field("Last name", "", "last_name", v.last_name, "text"), areasEditor(v.areas), field("About me", "What I should know about you when I write cards and drafts.", "about_me", v.about_me, "long"),
          field("Your email domains", "I never hide mail from these on my own.", "email_domains", v.email_domains, "list"), field("Priority people", "Each one's email address or phone number. I never hide their mail or texts on my own, and their cards come first when you sort by Importance.", "priority_senders", v.priority_senders, "list")),
        sec("Mail", row("Mailboxes", "", "You add and remove mailboxes in Thunderbird. I show the ones it has."), listRow("Hide list", "", hide), tick("Load email pictures", "", "load_email_pictures", v.load_email_pictures), tick("Mark as read when opened", "", "mark_read_when_opened", v.mark_read_when_opened)),
        sec("Sending", tick("Sending", "Off stops every email, text, invite answer and unsubscribe.", "sending_on", v.sending_on), field("Daily cap on rule sends", "The most I may send in a day through rules you allowed to send.", "rule_send_cap", v.rule_send_cap, "number")),
        sec("Cards", listRow("Card formats", "The ways a card can be laid out. A card's own small form joins this list when you use it the way it was meant.", forms),
          tick("Card button on every message", "", "card_button", v.card_button), field("Look-back for new cards, in days", "", "look_back_days", v.look_back_days, "number"), tick("Report back", "I tell you what I did after you answer a card.", "report_back", v.report_back)),
        sec("Texts", row("Your phone", "", D.button("Link your phone", () => D.linkPhone())))),
      h("div", { class: "col", style: "gap:16px" },
        sec("Appearance", mirror("look", "Style")),
        sec("Calendars", cals),
        sec("Contacts", cons),
        sec("Rule book", book),
        sec("Automation", row("My writing style", "I read your sent mail and learn your greetings, sign-offs and phrases.", job("Learn it again", "style", st, (r) => !!(r && r.queued != null), "Started. It goes on by itself."), st)),
        sec("Add-ons", adds),
        sec("Scheduled tasks", tks),
        sec("Checking and AI", tick("Check for new mail and texts", "Every 15 minutes.", "checking", v.checking),
          row("Check now", "Runs the 15-minute check at once: new mail and texts, cards that are due, and a new version of the assistant.", job("Check now", "check_now", cn, (r) => !!(r && r.started), "Started. New cards come in as they are made."), cn), field("Daily AI limit, in tokens", "Empty means no limit. When a limit is reached, background work waits until tomorrow. What you type and press still runs.", "daily_ai_limit", v.daily_ai_limit === 0 ? "" : v.daily_ai_limit, "number"),
          field("AI model", "", "ai_model", v.ai_model, "text"),
          tick("Start a new chat session every day", "After midnight the chat's session writes its notes and a new one starts. Off: one session goes on until you press Start a new chat session.", "daily_session", v.daily_session),
          row("New chat session", "Clears the chat and starts a new session now. The old session writes its notes first, and the notes are kept.", job("Start a new chat session", "new_session", ns, (r) => !!(r && (r.queued != null || r.fresh || r.waiting)), "Done. The chat is cleared, and your next message starts a new session."), ns, clearNotes())),
        sec("Phone alerts", row("Alerts here", "On your Android phone: open this page in Chrome, choose Install app in Chrome's menu, open it from your home screen, then press this there.", D.button("Turn on notifications", () => alertsOn(al)), al), v.phone_alerts ? tick("Alerts", "", "phone_alerts", v.phone_alerts) : null, field("Quiet hours", "Written like 22:00-07:00. Empty for none.", "quiet_hours", v.quiet_hours, "text")),
        sec("Password", password(), row("Sign out", "Signs out every phone and computer that has this page open.", D.button("Sign out everywhere", D.signOutAll))),
        sec("Setup", row("Setup steps", "Start with Windows, the address for your phone, and any other step you skipped. On the computer your assistant runs on.", D.button("Open the setup steps", () => D.go("setup"), "own"))),
        sec("Updates", row("Version", "", ver), row("Change log", "What each version changed, newest first.", D.button("Show the change log", (e) => changeLog(logBox, e.target)), logBox), row("This assistant", "", job("Update", "update", up, (r) => !!(r && r.updating), "Updating. The page comes back by itself."), job("Put the last update back", "restore", up, (r) => !!(r && r.restored), "Put back."), up))));
    versionNow(ver); formats(forms); hideList(hide); calendars(cals); contactsGoTo(cons); D.ruleBook.show(book); D.additions.show(adds); tasks(tks);
    reveal();
  }

  // row 235: your scheduled tasks in one plain list: each one's name, what it does and when, each saved by itself when changed; On, Run now,
  // Delete, and its past runs. A task is made by asking in the chat or on a card.
  async function tasks(el) {
    const r = await desk.data("tasks", {});
    if (D.bad(r) || !Array.isArray(r.tasks)) { el.replaceChildren(h("p", { class: "small" }, "Your scheduled tasks could not be read. " + D.why(r))); return; }
    if (!r.tasks.length) { el.replaceChildren(h("p", { class: "small" }, "None yet. Ask in the chat for something to be done every day, every week or at a set time, and it shows here.")); return; }
    el.replaceChildren(...r.tasks.map((t) => {
      const said = status(), runs = h("div", {}, "Reading its runs."), next = h("p", { class: "small" });
      const nextIs = (x) => { next.textContent = x ? "Next run " + x.replace("T", " at ").slice(0, 22) + "." : "It is not set to run again."; };
      const put = async (task, word) => {
        said.textContent = "Saving.";
        const x = await desk.press("task_change", { name: t.name, task });
        const ok = !!(x && x.changed); said.textContent = ok ? word || "Saved." : "Not saved: " + D.why(x);
        if (ok) nextIs(x.next);
        return ok;
      };
      const text = (label, value, long, key) => {
        const i = long ? h("textarea", { rows: 3, class: "short" }) : h("input", { type: "text" }); i.value = value || "";
        i.onchange = () => put({ [key]: i.value.trim() });
        return h("label", {}, h("span", { class: "small" }, label), i);
      };
      const on = h("input", { type: "checkbox" }); on.checked = !!t.on;
      on.onchange = async () => { const want = on.checked; if (!(await put({ on: want }, want ? "On." : "Off."))) on.checked = !want; };
      const run = D.onceButton("Run now", async () => { const x = await desk.press("task_run", { name: t.name }); if (x && x.repeat) return x; said.textContent = x && x.card != null ? "Started. Its card comes in when it is written." : x && x.waits ? "It waits for its last run to end, then runs by itself." : "Not started: " + D.why(x); past(runs, t.name); return x && (x.card != null || x.waits) ? x : { ok: false, why: D.why(x) }; }, { cls: "sm", quiet: true });
      const del = D.onceButton("Delete", async () => { const x = await desk.press("task_delete", { name: t.name }); if (x && x.deleted) tasks(el); else if (!(x && x.repeat)) said.textContent = "Not deleted: " + D.why(x); return x && (x.deleted || x.repeat) ? x : { ok: false, why: D.why(x) }; }, { cls: "sm", quiet: true, stay: true, title: "It runs no more. Cards it made stay." });
      nextIs(t.on && t.next); past(runs, t.name);
      return h("div", { class: "col hideline", "data-task": t.name }, text("Name", t.title, false, "title"), text("What it does", t.prompt, true, "prompt"), text("When", t.says, false, "when"), next,
        h("div", { class: "row" }, h("label", { class: "tick" }, on, "On"), run, del, said), listRow("Past runs", "", runs));
    }));
  }
  async function past(el, name) {
    const r = await desk.data("task_runs", { name });
    if (D.bad(r) || !Array.isArray(r.runs)) { el.replaceChildren(h("p", { class: "small" }, "Its runs could not be read. " + D.why(r))); return; }
    if (!r.runs.length) { el.replaceChildren(h("p", { class: "small" }, "It has not run yet.")); return; }
    el.replaceChildren(...r.runs.map((x) => h("div", { class: "row" }, h("span", { class: "grow small" }, String(x.at).replace("T", " at ") + (x.by === "you" ? ", run by you: " : ": ") +
      (x.state === "failed" ? "it did not start. " + (x.why || "") : x.state === "skipped" ? "skipped: " + (x.why || "") + "." : x.state === "waiting" ? "waited: " + (x.why || "") + "." : x.card_state === "closed" ? "its card is closed." : "its card is open.")),
      x.card != null && x.state !== "failed" ? D.button("Open its card", () => D.openCard(x.card), "sm") : null)));
  }

  // decision 183: the format library: each format's name, what it is for, when it was added and how often a card used it; a saved one has Remove
  async function formats(el) {
    const r = await desk.data("formats", {});
    if (D.bad(r) || !Array.isArray(r.formats)) { el.replaceChildren(h("p", { class: "small" }, "The card formats could not be read. " + D.why(r))); return; }
    el.replaceChildren(...r.formats.map((f) => {
      const said = status(), b = f.builtin ? null : D.onceButton("Remove", async () => {
        const x = await desk.press("format_remove", { name: f.name });
        if (x && x.removed) formats(el); else if (!(x && x.repeat)) said.textContent = "Not removed: " + D.why(x);
        return x && (x.removed || x.repeat) ? x : { ok: false, why: D.why(x) };
      }, { cls: "sm", quiet: true, stay: true, title: "Takes it out of the list. A card that shows it now keeps it." });
      return h("div", { class: "row hideline", "data-format": f.name }, h("span", { class: "grow" }, h("b", {}, f.name), h("p", { class: "small" }, f.says),
        h("p", { class: "small" }, (f.builtin ? "Built in" : "Added " + f.added) + ". Used " + (f.used === 1 ? "once" : f.used + " times") + ".")), b, said);
    }));
  }

  // decision 183: the Updates view on a card about an update: the same version line and change log as Settings, Updates
  D.updatesView = (box) => {
    const ver = h("div", {}, "Reading the version."), logBox = h("div", { class: "col", style: "gap:10px;display:none" });
    box.replaceChildren(row("Version", "", ver), row("Change log", "What each version changed, newest first.", D.button("Show the change log", (e) => changeLog(logBox, e.target)), logBox));
    versionNow(ver);
  };

  // Settings, Updates: the version running, the one waiting, and the change log behind a button
  async function versionNow(el) {
    const r = await desk.data("versions", {});
    el.textContent = D.bad(r) ? "Not known: " + D.why(r) : "Version " + (r.version || "not known") + (r.waiting ? ". Version " + r.waiting + " is ready: Update puts it in."
      : r.failed ? ", the newest on this computer. The last try to fetch a new version failed: " + r.failed + ". It is tried again at each check."
      : r.fetching ? ". Version " + r.fetching + " is on GitHub and is being fetched; a card says when it is ready."
      : r.checked ? ", the newest there is, checked " + r.checked + "." : ", the newest on this computer; GitHub is asked at the next check.");
  }
  async function changeLog(el, b) {
    if (el.style.display !== "none") { el.style.display = "none"; b.textContent = "Show the change log"; return; }
    el.style.display = ""; b.textContent = "Hide the change log"; el.replaceChildren(h("div", {}, "Reading the change log."));
    const r = await desk.data("versions", {});
    if (D.bad(r)) { el.replaceChildren(h("div", {}, "Not read: " + D.why(r))); return; }
    el.replaceChildren(...(r.log || []).map((v) => h("div", {}, h("b", {}, "Version " + v.version), h("ul", {}, ...(v.lines || []).map((x) => h("li", {}, x))))));
  }

  // note 44: each section folds under its heading, as the Mail tab's account labels do; all start folded, several may be open, and what is open
  // stays open while the page does. A section is opened from elsewhere by its heading or by one of its rows' names (open("Priority people")).
  const opened = new Set();
  function fold(t, k) {
    const body = h("div", { class: "foldbody" }, k), head = h("button", { type: "button", class: "foldhead", "aria-expanded": "false" }, t);
    const set = (on) => { body.hidden = !on; head.setAttribute("aria-expanded", String(on)); if (on) opened.add(t); else opened.delete(t); };
    head.addEventListener("click", () => set(body.hidden));
    const s = h("section", { class: "glass" }, h("h2", {}, head), body);
    G.heads[t] = { set, el: s, names: k.flat(3).map((x) => x && x.getAttribute && x.getAttribute("data-name")).filter(Boolean) };
    set(opened.has(t));
    return s;
  }
  function reveal() {
    const n = G.want, s = n && Object.entries(G.heads || {}).find(([t, x]) => t === n || x.names.includes(n));
    if (!s) return;
    G.want = null; s[1].set(true);
    if (s[1].el.scrollIntoView) s[1].el.scrollIntoView({ block: "start" });
  }
  function open(name) { G.want = name; if (D.section !== "settings") D.go("settings"); else reveal(); }
  D.sections.settings = { show, open, changed(all) { if (D.ruleBook) D.ruleBook.changed(all); } };
})();
