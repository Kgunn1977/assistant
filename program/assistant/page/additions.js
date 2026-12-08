// Add-ons: Settings' Add-ons section (one entry per add-on, the official ones and your own, each with its switch; your own have Change and Remove; Add an add-on
// opens the add-on's own card, where all talk about it happens), your style sheet, loaded last, and each add-on's one section, reached from its section button. A page piece sits in its own frame with another
// origin. It can ask: parent.postMessage({ask: "words"}, "*"); the words go to the main session and the answer shows in the chat. One with a Claude
// connection also gets that connection's answers back in the page (decision 163): postMessage({use: "what to look up or do", ask: "its own id"}) starts
// a connector run, answered in the frame as {queued: {ask}} and then {answer: {ask, state, ok, words, at}}; postMessage({last: "id"}) gives the answer
// kept for that id at once (state null when there is none). Anything that acts waits for your Allow on a card first. It never presses.
// The frame takes the page's look (its colors and letters) and follows it the moment the look changes: only this page can send it a look.
"use strict";
(function () {
  const A = { was: "", r: null, frames: new Map(), conn: new Map(), timer: null, list: null, lines: null, want: null, faces: null };
  const door = async (f, tool, args) => { try { return await (await fetch("/door", { method: "POST", headers: { "Content-Type": "application/json", "X-Desk-Pass": A.frames.get(f) }, body: JSON.stringify({ tool, args }) })).json(); } catch (x) { return null; } };
  const tell = (f, data) => { if (f.isConnected && f.contentWindow) f.contentWindow.postMessage(data, "*"); };
  // an ask's answer, looked for until it comes: every 2 s for 5 minutes, then every 15 s for an hour (an Allow may wait for him)
  // one that waits for an Allow is told so (state allow), and followed on until the Allow's run answers
  const following = new Set();
  async function follow(f, ask) {
    const key = A.frames.get(f) + " " + ask;
    if (following.has(key)) return;
    following.add(key);
    const start = Date.now();
    let told = "";
    try {
      while (f.isConnected && Date.now() - start < 3600e3) {
        await new Promise((ok) => setTimeout(ok, Date.now() - start < 300e3 ? 2000 : 15000));
        const r = await door(f, "apptools", { op: "answer", ask });
        if (r && r.state === "answered") { tell(f, { answer: Object.assign({ ask }, r) }); return; }
        if (r && r.state === "allow") { if (told !== r.at) { told = r.at; tell(f, { answer: Object.assign({ ask }, r) }); } continue; }
        if (!r || r.state == null || r.refused) { tell(f, { answer: { ask, state: "failed", ok: false, words: "It could not be followed: " + D.why(r) } }); return; }
      }
    } finally { following.delete(key); }
  }
  const ADDS = "addon:";
  // no outside address; only the looks' own font files, from the assistant itself
  const rules = () => "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; font-src " + location.origin + "/page/fonts/";
  const VARS = ["--bg", "--surface", "--solid", "--sunk", "--line", "--soft", "--field-line", "--fg", "--fg2", "--fg3", "--accent", "--accent-fg", "--accent-soft",
    "--warn", "--ok", "--r", "--r-sm", "--r-btn"];
  // the frame's first lines: the look, and the one listener that takes a new look, only from this page
  const BOOT = "<script>addEventListener('message',function(e){if(e.source===parent&&e.data&&typeof e.data.look==='string'){var s=document.getElementById('addon-look');if(s)s.textContent=e.data.look;}});<\/script>";
  const title = (a) => a.name.replace(/^as-/i, "").replace(/-/g, " ").replace(/^./, (c) => c.toUpperCase());
  const paged = (a) => a.on;                            // every add-on that is on has its one section (row 262)

  function faces() {                                    // the looks' typefaces (fonts.css), with the assistant's own full addresses
    if (A.faces !== null) return A.faces;
    let out = "";
    for (const s of document.styleSheets) {
      if (!s.href || !/\/fonts\.css$/.test(s.href)) continue;
      try { for (const r of s.cssRules) if (r instanceof CSSFontFaceRule) out += r.cssText.replace(/url\((['"]?)([^'")]+)\1\)/g, (m, q, u) => 'url("' + new URL(u, s.href).href + '")') + "\n"; } catch (e) { out = ""; }
    }
    return (A.faces = out);
  }
  // the look as it is on the page now: its colors, letters and corners, and plain buttons, fields and panels drawn as the assistant draws them
  function look() {
    const root = D.el.root, cs = getComputedStyle(root), head = root.querySelector("h1"), hs = head ? getComputedStyle(head) : cs;
    const v = VARS.map((n) => { const x = cs.getPropertyValue(n).trim(); return x ? n + ":" + x + ";" : ""; }).join("");
    return faces() + ":root{" + v + "color-scheme:" + (cs.colorScheme || "normal") + "}\n" +
      "html,body{margin:0;background:transparent;color:var(--fg);font-family:" + cs.fontFamily + ";font-size:" + cs.fontSize + ";line-height:1.5}\n" +
      "body{padding:4px}h1,h2,h3{font-family:" + hs.fontFamily + ";margin:.2em 0 .5em}a{color:var(--accent)}.small{color:var(--fg2);font-size:.9em}\n" +
      ".panel{background:var(--surface);border:1px solid var(--line);border-radius:var(--r,18px);padding:16px}\n" +
      "button{font:inherit;color:var(--fg);background:var(--sunk);border:1px solid var(--line);border-radius:var(--r-btn,12px);padding:6px 14px;cursor:pointer}\n" +
      "button.main{background:var(--accent);border-color:var(--accent);color:var(--accent-fg)}\n" +
      "input,select,textarea{font:inherit;color:var(--fg);background:var(--sunk);border:1px solid var(--field-line,var(--line));border-radius:var(--r-sm,10px);padding:6px 8px}\n";
  }
  function frame(p) {
    const f = h("iframe", { class: "addonframe", title: p.name, sandbox: "allow-scripts allow-popups allow-popups-to-escape-sandbox", referrerpolicy: "no-referrer" });
    f.srcdoc = '<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="' + rules() + '"><style id="addon-look">' + look() + "</style>" + BOOT + p.html;
    A.frames.set(f, p.pass); A.conn.set(f, p.connection || null);
    return f;
  }
  // an add-on's one section (row 255): its page part in its frame, or, for one made before it had a page, what it does
  function page(el, id) {
    const r = A.r || {}, a = (r.addons || []).find((x) => x.id === id), p = a && a.page ? (r.pieces || []).find((x) => x.name === a.page) : null;
    for (const f of [...A.frames.keys()]) if (!f.isConnected) A.frames.delete(f);
    if (!a) { el.replaceChildren(D.empty("This add-on is not there any more.")); return; }
    const body = p ? frame(p) : h("p", {}, a.page ? "Its page could not be read. " + (a.why_off || "") : "It has no view of its own yet.");
    D.frame(el, a.title, h("div", { class: "col addonpage", style: "gap:12px" }, a.says ? h("p", { class: "small" }, a.says) : null, body));
  }
  // each add-on that is on adds exactly one section button, before Settings, named as the user calls it; its parts never get one (row 255)
  function nav(r) {
    for (const b of [...D.el.nav.querySelectorAll('[data-sec^="' + ADDS + '"]')]) b.remove();
    for (const k of Object.keys(D.sections)) if (k.startsWith(ADDS)) delete D.sections[k];
    const before = D.el.nav.querySelector('[data-sec="settings"]');
    for (const a of (r.addons || []).filter(paged)) {
      const id = ADDS + a.id;
      D.sections[id] = { show: (el) => page(el, a.id) };
      D.el.nav.insertBefore(h("button", { type: "button", class: "btn" + (D.section === id ? " on" : ""), "data-sec": id, on: { click: () => D.go(id) } }, a.title), before);
    }
    if (A.want && D.sections[A.want]) { D.go(A.want); A.want = null; }
    else if (D.section && D.section.startsWith(ADDS)) D.go(D.sections[D.section] ? D.section : "cards");      // drawn again as it is now
  }

  async function load() {
    const r = await desk.data("additions", {});
    if (D.bad(r) || JSON.stringify(r) === A.was) return;
    A.was = JSON.stringify(r); A.r = r;
    let css = document.getElementById("mystyle");
    if (!css) { css = h("style", { id: "mystyle" }); document.head.append(css); }
    css.textContent = r.style || "";
    nav(r);
    if (A.list && A.list.isConnected) draw(A.list, r);
    if (A.lines && A.lines.isConnected) draw(A.lines, r, true);
  }
  addEventListener("message", async (e) => {
    const f = [...A.frames.keys()].find((x) => x.contentWindow === e.source), d = e.data || {};
    if (!f) return;
    if (typeof d.use === "string") {                                             // its connection, answered in the page
      if (!d.use.trim() || !A.conn.get(f)) { tell(f, { answer: { ask: String(d.ask || ""), state: "failed", ok: false, words: "This add-on has no Claude connection to use." } }); return; }
      const ask = String(d.ask || "").slice(0, 80) || String(Date.now());
      const r = await door(f, "apptools", { op: "use", connector: A.conn.get(f), task: d.use.slice(0, 4000), ask });
      if (r && r.queued != null) { tell(f, { queued: { ask: r.ask } }); follow(f, r.ask); }
      else tell(f, { answer: { ask, state: "failed", ok: false, words: "It could not be asked: " + D.why(r) } });
      return;
    }
    if (typeof d.last === "string" && A.conn.get(f)) {
      const r = await door(f, "apptools", { op: "answer", ask: d.last.slice(0, 80) });
      tell(f, { answer: Object.assign({ ask: d.last }, r || { state: null }) });
      if (r && (r.state === "waiting" || r.state === "allow")) follow(f, d.last);
      return;
    }
    const words = d.ask;
    if (typeof words !== "string" || !words.trim()) return;
    let r;
    try { r = await (await fetch("/door", { method: "POST", headers: { "Content-Type": "application/json", "X-Desk-Pass": A.frames.get(f) }, body: JSON.stringify({ tool: "ask", args: { request: words.slice(0, 4000) } }) })).json(); } catch (x) { r = null; }
    D.note(r && r.asked ? "Your page piece asked. The answer comes in the chat." : "Your page piece could not ask: " + D.why(r), !(r && r.asked));
  });

  // Settings' Add-ons (row 255): one entry for each add-on, however many parts it has, under the name the user calls it: the ready-made ones,
  // each with its switch; your own, each with its switch, Change (row 267) and one Remove (row 260); and Add an add-on. Added instruction lines (kind brief) are no
  // add-on: lines=true draws them for the Rule book instead (decision 153).
  function draw(el, r, lines) {
    if (D.bad(r) || !Array.isArray(r.list)) { el.replaceChildren(h("p", {}, "Your add-ons could not be read. " + D.why(r))); return; }
    const one = (a) => {
      const name = a.title || title(a), said = h("span", { class: "small", role: "status" }), i = h("input", { type: "checkbox", "aria-label": name + " on" });
      i.checked = !!a.on;
      i.onchange = async () => {
        const want = i.checked; i.disabled = true;
        const x = await desk.press("addon_switch", a.id != null ? { addon: a.id, on: want } : { name: a.name, on: want });
        i.disabled = false;
        if (x && x.on === want) { said.textContent = want ? "On." : "Off."; load(); } else { i.checked = !want; said.textContent = "Not switched: " + D.why(x); }
      };
      const b = a.official || (a.id == null && a.change == null) ? null : D.onceButton("Remove", async () => {
        const x = a.id != null ? await desk.press("addon_remove", { addon: a.id }) : await desk.press("change_undo", { change: a.change });
        if (x && x.undone) load(); else if (!(x && x.repeat)) said.textContent = "Not removed: " + D.why(x);
        return x && (x.undone || x.repeat) ? x : { ok: false, why: D.why(x) };
      }, { cls: "sm", quiet: true, stay: true, title: a.id != null ? "Takes " + name + " off the assistant: its section and everything it does in the background. A copy is kept." :
        "Takes these instructions off the assistant." });
      // row 267: Change, on each of your own add-ons: opens its card with its plan as built now (or its card already open), where it is changed
      const c = lines || a.official || a.id == null ? null : D.onceButton("Change", () => changeOne(a), { cls: "sm",
        title: "Opens " + name + "'s card with its plan as it is now, where you say what to change. Only what changes is built again." });
      return h("div", { class: "row hideline" }, h("span", { class: "grow" }, name, a.says ? h("p", { class: "small" }, a.says) : null,
        !a.why_off ? null : h("p", { class: "small" }, (a.on ? "Part of it stopped: " : "Switched off: ") + a.why_off)), h("label", { class: "tick" }, i, "On"), c, b, said);
    };
    if (lines) {
      const mine = r.list.filter((a) => a.kind === "brief");
      el.hidden = !mine.length;                                // shown apart from the rules, and only while there are any (decision 159)
      el.replaceChildren(h("h2", {}, "Your added instructions"), h("p", { class: "small" }, "Older instructions added to the assistant before rules could do this. They are not rules: each is on until you remove it."), ...mine.map(one));
      return;
    }
    const all = Array.isArray(r.addons) ? r.addons : [], ready = all.filter((a) => a.official), own = all.filter((a) => !a.official);
    el.replaceChildren(
      h("h3", {}, "Ready-made add-ons"), ...(ready.length ? ready.map(one) : [h("p", { class: "small" }, "None yet. They come with updates.")]),
      h("h3", {}, "Your own add-ons"), ...(own.length ? own.map(one) : [h("p", { class: "small" }, "None yet.")]),
      h("div", { class: "row" }, D.onceButton("Add an add-on", addOne, { cls: "main", title: "Opens a card for the new add-on, where you and your assistant work out what it should do." })));
  }
  // the add procedure (row 236): a new add-on card, and all talk about the add-on on it; never in the page chat. Its button is gone while it opens (row 263).
  async function addOne() {
    const r = await desk.press("addon_new", {});
    if (r && r.card != null) { D.openCard(r.card); return r; }
    if (r && r.repeat) return r;
    return { ok: false, why: "The add-on's card could not be opened: " + D.why(r) };
  }
  // Change (row 267): the add-on's card, one only; the button is gone while it opens
  async function changeOne(a) {
    const r = await desk.press("addon_change", { addon: a.id });
    if (r && r.card != null) { D.openCard(r.card); return r; }
    if (r && r.repeat) return r;
    return { ok: false, why: "Its card could not be opened: " + D.why(r) };
  }
  D.additions = {
    start() {
      const want = decodeURIComponent((location.hash || "").slice(1));
      if (want.startsWith(ADDS)) A.want = want;           // a reload on an add-on's page comes back to it once its button is there
      load();
      D.listeners.push((c) => { if (!c.card && !c.again) return; clearTimeout(A.timer); A.timer = setTimeout(load, 1500); });      // a change card was made or undone
    },
    async show(el) { A.list = el; draw(el, await desk.data("additions", {})); },
    lines() { const el = h("section", { class: "glass col" }, D.empty("Reading your added instructions.")); A.lines = el; desk.data("additions", {}).then((r) => draw(el, r, true)); return el; },      // for the Rule book
    // decision 183: an add-on's own view of an item, placed on a card: its page in its frame, as on its own page, told the item with postMessage({item})
    place(name, item) {
      const box = h("div", { class: "col addonpage" }, D.empty("Opening the add-on."));
      (A.r ? Promise.resolve(A.r) : desk.data("additions", {})).then((r) => {
        const a = ((r && r.list) || []).find((x) => x.name === name), p = ((r && r.pieces) || []).find((x) => x.name === name);
        if (!a || !a.on) { box.replaceChildren(D.empty("This add-on is not there, or is switched off.")); return; }
        if (!p) { box.replaceChildren(h("p", { class: "small" }, a.says || "It has no page of its own.")); return; }
        const f = frame(p);
        if (item != null) f.addEventListener("load", () => tell(f, { item }));
        const whole = ((r && r.addons) || []).find((x) => (x.parts || []).includes(name));      // named as the add-on, never its part (row 255)
        box.replaceChildren(h("b", {}, whole ? whole.title : title(a)), f);
      });
      return box;
    },
    paint() {                                              // the look changed: every add-on page open now follows at once
      if (!A.frames.size) return;
      const css = look();
      for (const f of A.frames.keys()) if (f.isConnected && f.contentWindow) f.contentWindow.postMessage({ look: css }, "*");
    },
  };
})();
