// Settings: each choice is saved by itself when you change it, and says so only when the desk has saved it.
"use strict";
(function () {
  const G = { box: null };
  const get = async (n) => { const v = await desk.data("setting", { name: n }); return v && typeof v === "object" && v.ok === false ? undefined : v; };

  function row(title, about, ...v) { return h("div", { class: "set" }, h("span", { class: "n" }, title), h("div", { class: "v" }, v, about ? h("p", { class: "small" }, about) : null)); }
  function status() { return h("span", { class: "small", role: "status" }); }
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
  // text, a list (one to a line) or a whole number
  function field(title, about, name, v, kind) {
    const said = status(), i = kind === "text" || kind === "number" ? h("input", { type: "text" }) : h("textarea", { rows: 3, class: "short" });
    if (v === undefined) { said.textContent = "This could not be read."; i.disabled = true; } else i.value = Array.isArray(v) ? v.join("\n") : kind === "number" && v !== "" ? Number(v).toLocaleString("en-US") : v;
    i.onchange = () => {
      let x = i.value.trim();
      if (kind === "list") x = x.split(/[\s,;]+/).filter(Boolean);
      if (kind === "number") { x = Number(x.replace(/[, ]/g, "")); if (!Number.isInteger(x)) { said.textContent = "Not saved: it needs a whole number."; return; } }
      save(name, x, said);
    };
    return row(title, about, h("label", {}, h("span", { class: "vh" }, title), i), said);
  }

  // the areas of your life: each with its role, people, notes and email addresses; saved together with Save areas
  const peopleText = (p) => (p || []).map((x) => x.name + (x.address && x.address !== x.name ? " <" + x.address + ">" : "")).join(", ");
  const peopleOf = (t) => t.split(/\s*[,;\n]\s*/).map((s) => s.trim()).filter(Boolean).map((s) => {
    const m = s.match(/^(.*?)\s*<\s*([^<>\s]+)\s*>$/); if (m) return { name: m[1].trim() || m[2], address: m[2].toLowerCase() };
    return /^[^@\s]+@[^@\s]+\.[a-z]{2,}$/i.test(s) ? { name: s, address: s.toLowerCase() } : { name: s, address: "" };
  });
  function areasEditor(v) {
    const box = h("div", { class: "col", style: "gap:12px" }), said = status(), rows = [];
    if (v === undefined) return row("Your areas", "", "This could not be read.");
    const input = (label, value, long) => { const i = long ? h("textarea", { rows: 2, class: "short" }) : h("input", { type: "text" }); i.value = value || ""; return [h("label", { class: "small" }, label, i), i]; };
    function add(a) {
      const [ln, n] = input("Name", a.name), [lr, r] = input("Your role", a.role), [lp, p] = input("People you work closely with, as Name <address>, commas between", peopleText(a.people), true),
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
      return row(words, "", boxes.map((b, n) => h("label", { class: "tick" }, b, live[n].name)), said2);
    };
    el.replaceChildren(row("New events go on", "", w.length ? pick : "There is no calendar you can write to.", said), list("calendars_to_show", show, "Show in Calendar"), list("calendars_in_today", today, "Show in Today"));
  }

  function secret(title, about, kind, face) {
    const said = status(), i = h("input", { type: "password", autocomplete: "off" }), b = D.button(face, async () => {
      if (!i.value.trim()) { said.textContent = "Paste it first."; return; }
      b.disabled = true; const r = await desk.press("keep_key", { name: kind, key: i.value }); b.disabled = false;
      if (r && r.kept) { i.value = ""; said.textContent = "Kept. Cards go on by themselves if it is right."; } else said.textContent = "Not kept: " + D.why(r);
    });
    return row(title, about, h("label", {}, h("span", { class: "vh" }, title), i), b, said);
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
    if (D.bad(k) || !k.key) { said.textContent = "Phone alerts are not ready on the desk yet" + (D.bad(k) ? ": " + D.why(k) : "."); return; }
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
      "checking", "daily_ai_limit", "ai_model", "phone_alerts", "quiet_hours"], v = {};
    const got = await Promise.all(names.map(get)); names.forEach((n, i) => { v[n] = got[i]; });
    if (G.box !== box) return;
    const sec = (t, ...k) => h("section", { class: "glass" }, h("h2", {}, t), k), hide = h("div", {}, "Reading the hide list."), cals = h("div", {}, "Reading your calendars."), adds = h("div", {}, "Reading your additions."), al = status(), st = status(), up = status();
    const mirror = (id, label) => { const from = document.getElementById(id), s = from.cloneNode(true); s.removeAttribute("id"); s.value = from.value; s.onchange = () => { from.value = s.value; from.dispatchEvent(new Event("change")); }; return row(label, "", s); };
    const job = (face, kind, said, good, done) => D.button(face, async (e) => { e.target.disabled = true; const r = await desk.press(kind, {}); e.target.disabled = false; said.textContent = good(r) ? done : "Not done: " + D.why(r); });
    box.replaceChildren(
      h("div", { class: "col", style: "gap:16px" },
        sec("You", field("First name", "", "first_name", v.first_name, "text"), field("Last name", "", "last_name", v.last_name, "text"), areasEditor(v.areas), field("About me", "What I should know about you when I write cards and drafts.", "about_me", v.about_me, "long"),
          field("Your email domains", "I never hide mail from these on my own.", "email_domains", v.email_domains, "list"), field("Priority people", "Their email addresses. I never hide their mail on my own, and their cards come first.", "priority_senders", v.priority_senders, "list")),
        sec("Mail", row("Mailboxes", "", "You add and remove mailboxes in Thunderbird. I show the ones it has."), row("Hide list", "", hide), tick("Load email pictures", "", "load_email_pictures", v.load_email_pictures), tick("Mark as read when opened", "", "mark_read_when_opened", v.mark_read_when_opened)),
        sec("Sending", tick("Sending", "Off stops every email, text, invite answer and unsubscribe.", "sending_on", v.sending_on), field("Daily cap on rule sends", "The most I may send in a day through rules you allowed to send.", "rule_send_cap", v.rule_send_cap, "number")),
        sec("Cards", tick("Card button on every message", "", "card_button", v.card_button), field("Look-back for new cards, in days", "", "look_back_days", v.look_back_days, "number"), tick("Report back", "I tell you what I did after you answer a card.", "report_back", v.report_back)),
        sec("Texts", row("Your phone", "", D.button("Link your phone", () => D.linkPhone())))),
      h("div", { class: "col", style: "gap:16px" },
        sec("Appearance", mirror("look", "Style"), mirror("theme", "Theme")),
        sec("Calendars", cals),
        sec("Automation", row("Rule book", "", D.button("Open the Rule book", () => D.go("rules"), "own")), row("My writing style", "I read your sent mail and learn your greetings, sign-offs and phrases.", job("Learn it again", "style", st, (r) => !!(r && r.queued != null), "Started. It goes on by itself."), st)),
        sec("Your additions", adds),
        sec("Checking and AI", tick("Check for new mail and texts", "Every 15 minutes.", "checking", v.checking), field("Daily AI limit, in tokens", "Empty means no limit. When a limit is reached, background work waits until tomorrow. What you type and press still runs.", "daily_ai_limit", v.daily_ai_limit === 0 ? "" : v.daily_ai_limit, "number"),
          field("AI model", "", "ai_model", v.ai_model, "text"), secret("Claude's sign-in", "When a card says the sign-in is refused or has expired: open a command window, type claude setup-token, sign in, and paste the code here.", "claude signin", "Keep it")),
        sec("Phone alerts", row("Alerts here", "On your Android phone: open this page in Chrome, choose Install app in Chrome's menu, open it from your home screen, then press this there.", D.button("Turn on notifications", () => alertsOn(al)), al), v.phone_alerts ? tick("Alerts", "", "phone_alerts", v.phone_alerts) : null, field("Quiet hours", "Written like 22:00-07:00. Empty for none.", "quiet_hours", v.quiet_hours, "text")),
        sec("Password", password(), row("Sign out", "Signs out every phone and computer that has this page open.", D.button("Sign out everywhere", D.signOutAll))),
        sec("Setup", row("Setup steps", "Start with Windows, the address for your phone, and any other step you skipped. On the computer your desk runs on.", D.button("Open the setup steps", () => D.go("setup"), "own"))),
        sec("Updates", row("This desk", "", job("Update", "update", up, (r) => !!(r && r.updating), "Updating. The page comes back by itself."), job("Put the last update back", "restore", up, (r) => !!(r && r.restored), "Put back."), up))));
    hideList(hide); calendars(cals); D.additions.show(adds);
  }
  D.sections.settings = { show };
})();
