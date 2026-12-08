// Add-ons: Settings' Add-ons section (the official ones and your own, each with its switch; your own keep Undo; Add an add-on opens the add-on's own
// card, where all talk about it happens), your style sheet, loaded last, and each add-on's own page, reached from the section buttons. A page piece sits in its own frame with another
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
  const paged = (a) => a.on && a.kind !== "style" && a.kind !== "brief";        // a style sheet or added lines change the assistant itself: no page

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
  // an add-on's own page: its frame, or, for one with no page piece, what it does
  function page(el, name) {
    const r = A.r || {}, a = (r.list || []).find((x) => x.name === name), p = (r.pieces || []).find((x) => x.name === name);
    for (const f of [...A.frames.keys()]) if (!f.isConnected) A.frames.delete(f);
    if (!a) { el.replaceChildren(D.empty("This add-on is not there any more.")); return; }
    const body = p ? frame(p) : h("p", {}, a.kind === "page" ? "Its page could not be read. " + (a.why_off || "") : "It has no page of its own yet. Ask for one in the chat at the top.");
    D.frame(el, title(a), h("div", { class: "col addonpage", style: "gap:12px" }, a.says ? h("p", { class: "small" }, a.says) : null, body));
  }
  // each add-on that is on gets its own section button, before Settings
  function nav(r) {
    for (const b of [...D.el.nav.querySelectorAll('[data-sec^="' + ADDS + '"]')]) b.remove();
    for (const k of Object.keys(D.sections)) if (k.startsWith(ADDS)) delete D.sections[k];
    const before = D.el.nav.querySelector('[data-sec="settings"]');
    for (const a of (r.list || []).filter(paged)) {
      const id = ADDS + a.name;
      D.sections[id] = { show: (el) => page(el, a.name) };
      D.el.nav.insertBefore(h("button", { type: "button", class: "btn" + (D.section === id ? " on" : ""), "data-sec": id, on: { click: () => D.go(id) } }, title(a)), before);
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

  // Settings' Add-ons: the official ones, each with its switch; your own, each with its switch and Undo; and Add an add-on. Added instruction lines
  // (kind brief) are no add-on: lines=true draws them for the Rule book instead (decision 153).
  function draw(el, r, lines) {
    if (D.bad(r) || !Array.isArray(r.list)) { el.replaceChildren(h("p", {}, "Your add-ons could not be read. " + D.why(r))); return; }
    const one = (a) => {
      const said = h("span", { class: "small", role: "status" }), i = h("input", { type: "checkbox", "aria-label": title(a) + " on" });
      i.checked = !!a.on;
      i.onchange = async () => {
        const want = i.checked; i.disabled = true;
        const x = await desk.press("addon_switch", { name: a.name, on: want });
        i.disabled = false;
        if (x && x.on === want) { said.textContent = want ? "On." : "Off."; load(); } else { i.checked = !want; said.textContent = "Not switched: " + D.why(x); }
      };
      const b = a.official || a.change == null ? null : D.button("Undo", async () => {
        b.disabled = true;
        const x = await desk.press("change_undo", { change: a.change });
        if (x && x.undone) load(); else { b.disabled = false; said.textContent = "Not undone: " + D.why(x); }
      }, "sm", "Puts back what was there before this change.");
      return h("div", { class: "row hideline" }, h("span", { class: "grow" }, title(a) + (a.official || lines ? "" : " (" + a.kind + ")"), a.says ? h("p", { class: "small" }, a.says) : null,
        a.on || !a.why_off ? null : h("p", { class: "small" }, "Switched off: " + a.why_off)), h("label", { class: "tick" }, i, "On"), b, said);
    };
    if (lines) {
      const mine = r.list.filter((a) => a.kind === "brief");
      el.hidden = !mine.length;                                // shown apart from the rules, and only while there are any (decision 159)
      el.replaceChildren(h("h2", {}, "Your added instructions"), h("p", { class: "small" }, "Older instructions added to the assistant before rules could do this. They are not rules: each is on until you undo it."), ...mine.map(one));
      return;
    }
    const ready = r.list.filter((a) => a.official), own = r.list.filter((a) => !a.official && a.kind !== "brief");
    el.replaceChildren(
      h("h3", {}, "Ready-made add-ons"), ...(ready.length ? ready.map(one) : [h("p", { class: "small" }, "None yet. They come with updates.")]),
      h("h3", {}, "Your own add-ons"), ...(own.length ? own.map(one) : [h("p", { class: "small" }, "None yet.")]),
      h("div", { class: "row" }, D.button("Add an add-on", addOne, "main", "Opens a card for the new add-on, where you and your assistant work out what it should do.")));
  }
  // the add procedure (row 236): a new add-on card, and all talk about the add-on on it; never in the page chat
  async function addOne(e) {
    const b = e && e.currentTarget; if (b) b.disabled = true;
    const r = await desk.press("addon_new", {});
    if (b) b.disabled = false;
    if (r && r.card != null) D.openCard(r.card); else D.note("The add-on's card could not be opened: " + D.why(r), true);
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
        box.replaceChildren(h("b", {}, title(a)), f);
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
