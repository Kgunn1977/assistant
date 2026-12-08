// Add-ons: Settings' Add-ons section (one entry per add-on, the official ones and your own, each with its switch and three buttons: Change, its own
// Settings and Remove, row 315), your style sheet, loaded last, and each add-on's one section, reached from its section button. Add an add-on and
// Change are the only ways to build or change one (row 318): each opens the add-on's section in building mode, where the chat at the top talks it
// over with its builder and the section grows after each turn (row 316). A page piece sits in its own frame with another
// origin. It can ask: parent.postMessage({ask: "words"}, "*"); the words go to the main session and the answer shows in the chat. One with a Claude
// connection also gets that connection's answers back in the page (decision 163): postMessage({use: "what to look up or do", ask: "its own id"}) starts
// a connector run, answered in the frame as {queued: {ask}} and then {answer: {ask, state, ok, words, at}}; postMessage({last: "id"}) gives the answer
// kept for that id at once (state null when there is none). It may offer one act of its connection with the user's own input:
// postMessage({act: {tool, input, says}, ask}); the page draws, outside the frame, the button whose real press is the user's OK for exactly that act,
// once (rows 305, 306); the frame itself never presses it.
// It keeps its own data in the assistant: postMessage({keep: "key", value}), read back as window.addonKept at its start (row 272); and it runs its own
// add-on's timed part now: postMessage({run: "now"}), answered {ran: {state: running}} and then {ran: {state: done or failed, words}} (row 274).
// The frame takes the page's look (its colors and letters) and follows it the moment the look changes: only this page can send it a look.
// Its own settings (row 315): Settings' button for it opens its section and tells the frame postMessage({settings: true}); one whose plan has no
// settings view has that button greyed out.
"use strict";
(function () {
  // stage and boxes: each add-on's section frame, made once and kept on the page across section switches, so its data stays (row 272)
  const A = { was: "", r: null, frames: new Map(), conn: new Map(), part: new Map(), timer: null, list: null, lines: null, want: null, faces: null, stage: null, boxes: new Map(), rules: null, settings: null };
  const door = async (f, tool, args) => { try { return await (await fetch("/door", { method: "POST", headers: { "Content-Type": "application/json", "X-Desk-Pass": A.frames.get(f) }, body: JSON.stringify({ tool, args }) })).json(); } catch (x) { return null; } };
  const tell = (f, data) => { if (f.isConnected && f.contentWindow) f.contentWindow.postMessage(data, "*"); };
  // an ask's answer, looked for until it comes, however long (row 292): every 2 s for 5 minutes, then every 15 s (an Allow may wait for the user)
  // one that waits for an Allow is told so (state allow), and followed on until the Allow's run answers
  const following = new Set();
  async function follow(f, ask) {
    const key = A.frames.get(f) + " " + ask;
    if (following.has(key)) return;
    following.add(key);
    const start = Date.now();
    let told = "";
    try {
      while (f.isConnected) {
        await new Promise((ok) => setTimeout(ok, Date.now() - start < 300e3 ? 2000 : 15000));
        const r = await door(f, "apptools", { op: "answer", ask });
        if (r && r.state === "answered") { tell(f, { answer: Object.assign({ ask }, r) }); return; }
        if (r && r.state === "allow") { if (told !== r.at) { told = r.at; tell(f, { answer: Object.assign({ ask }, r) }); } continue; }
        if (!r || r.state == null || r.refused) { tell(f, { answer: { ask, state: "failed", ok: false, words: "It could not be followed: " + D.why(r) } }); return; }
      }
    } finally { following.delete(key); }
  }
  // row 274: a run its section started, followed until it ends, however long (row 292; every 3 s), its end told to the frame
  async function running(f, name) {
    const key = A.frames.get(f) + " run " + (name || "");
    if (following.has(key)) return;
    following.add(key);
    try {
      while (f.isConnected) {
        await new Promise((ok) => setTimeout(ok, 3000));
        const r = await door(f, "run", Object.assign({ op: "state" }, name ? { name } : {}));
        if (!r || r.state !== "running") { tell(f, { ran: r || { state: "failed", ok: false, why: "The assistant did not answer." } }); return; }
      }
    } finally { following.delete(key); }
  }
  const ADDS = "addon:";
  // row 292: pictures from anywhere on the web; no connection of its own (the door, this page and the assistant are reached only through the page,
  // row 275 (3) and (5)); the looks' own font files, from the assistant itself
  const rules = () => "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob: https:; media-src data: blob: https:; font-src " + location.origin + "/page/fonts/";
  const VARS = ["--bg", "--surface", "--solid", "--sunk", "--line", "--soft", "--field-line", "--fg", "--fg2", "--fg3", "--accent", "--accent-fg", "--accent-soft",
    "--warn", "--ok", "--r", "--r-sm", "--r-btn"];
  // the frame's first lines: the look, and the one listener that takes a new look, only from this page
  const BOOT = "<script>addEventListener('message',function(e){if(e.source===parent&&e.data&&typeof e.data.look==='string'){var s=document.getElementById('addon-look');if(s)s.textContent=e.data.look;}});<\/script>";
  // row 272: what the add-on kept in the assistant's store, there before its own script runs, so it draws from it at once: window.addonKept {key: value}
  const KEPT = (kept) => "<script>window.addonKept=" + JSON.stringify(kept && typeof kept === "object" ? kept : {}).replace(/</g, "\\u003c") + ";<\/script>";
  // row 313: the shared page parts (addon_kit.js), in every add-on's frame before its own page: its classes and window.kit
  const KIT = () => (typeof addonKit !== "undefined" && addonKit ? '<style id="addon-kit">' + addonKit.css + "</style><script>" + addonKit.js + "<\/script>" : "");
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
    f.srcdoc = '<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="' + rules() + '"><base target="_blank"><style id="addon-look">' + look() + "</style>" + KIT() + BOOT + KEPT(p.kept) + p.html;
    A.frames.set(f, p.pass); A.conn.set(f, p.connection || null); A.part.set(f, p.name);
    f.addEventListener("load", () => { f.dataset.ready = "1"; }, { once: true });
    return f;
  }
  // rows 305 and 306: an act its frame offers ({act: {tool, input, says}, ask}) is drawn here, outside the frame, as the button whose press is the
  // user's OK for exactly that act, once. The frame cannot reach this button: only a real press (isTrusted) on it counts; then its answer comes back
  // to the frame under its ask, as any answer does.
  async function offer(f, d) {
    const x = d.act || {}, ask = String(d.ask || "").slice(0, 80) || String(Date.now());
    const r = await desk.press("addon_offer", { part: A.part.get(f), tool: String(x.tool || ""), input: x.input && typeof x.input === "object" ? x.input : {}, says: String(x.says || ""), ask });
    if (!r || r.action == null) { tell(f, { answer: { ask, state: "failed", ok: false, words: "It could not be offered: " + D.why(r) } }); return; }
    const said = h("span", { class: "small grow" }, r.says || "");
    const box = h("div", { class: "row addonact", "data-action": String(r.action) }, said);
    const go = h("button", { type: "button", class: "btn main", title: "Does exactly this, once: " + (r.says || "") }, r.face || "OK, do it");
    go.addEventListener("click", async (e) => {
      if (!e.isTrusted || go.hidden) return;             // a click made by a script, the frame's or any other, is never the user's OK
      go.hidden = true;
      const y = await desk.press("addon_act", { part: A.part.get(f), action: r.action });
      if (y && y.queued != null) { box.remove(); tell(f, { queued: { ask: r.ask || ask } }); follow(f, r.ask || ask); }
      else { go.hidden = false; said.textContent = (r.says || "") + " Not done: " + D.why(y); }
    });
    box.append(go);
    f.after(box);
    tell(f, { answer: { ask: r.ask || ask, state: "allow", ok: true, words: "It waits for your press on the button below." } });
  }
  // an add-on's one section (row 255): what it does, the rules its own parts made that wait (row 270), and its page part in its frame, kept on the
  // page across switches (row 272); for one made before it had a page, what it does. In building mode (row 316): a line saying so, its Cancel, and
  // its page as far as it is built, drawn again after each builder turn.
  const building = (id) => ((A.r || {}).building || []).find((x) => x.id === id) || null;
  function page(el, id) {
    const r = A.r || {}, b = building(id), a = (r.addons || []).find((x) => x.id === id), p = a && a.page ? (r.pieces || []).find((x) => x.name === a.page) : null;
    for (const f of [...A.frames.keys()]) if (!f.isConnected) A.frames.delete(f);
    if (!a && !b) { el.replaceChildren(D.empty("This add-on is not there any more.")); shown(null); return; }
    const title = (b && b.title) || a.title, says = (a && a.says) || (b && b.says);
    A.rules = { id, box: h("div", { class: "col addonrules" }) };
    const mode = b ? h("div", { class: "col addonbuild", role: "status" },
      h("p", {}, b.state === "starting" ? "It is built. Answer the questions in the chat above to start its parts." :
        b.state === "checking" ? "The independent check is looking at it. Its result comes in the chat above." :
        (b.new ? "Building this add-on. " : "Changing this add-on. ") + "Talk it over in the chat above; it grows here after each answer. Say it is done when it is."),
      h("div", { class: "row" }, D.onceButton("Cancel", () => cancelOne(id), { cls: "sm", quiet: true, stay: true,
        title: b.new ? "Stops building it and takes off everything built for it." : "Stops the change and puts the add-on back as it was before." }))) : null;
    D.frame(el, title, h("div", { class: "col addonpage", style: "gap:12px" }, says ? h("p", { class: "small" }, says) : null, mode,
      A.rules.box, p ? null : h("p", {}, b ? "Nothing to show yet." : a.page ? "Its page could not be read. " + (a.why_off || "") : "It has no view of its own yet.")));
    drawRules();
    if (p) stageBox(id, p);
    shown(ADDS + id);
    if (A.settings === id && p) { A.settings = null; settingsOf(id); }
  }
  // row 315: its own settings view, inside its frame
  function settingsOf(id) {
    const b = A.boxes.get(id); if (!b) return;
    const f = b.frame, go = () => tell(f, { settings: true });
    if (f.dataset.ready) go(); else f.addEventListener("load", go, { once: true });
  }
  // row 272: each add-on's frame is made once and stays on the page, hidden while another section is shown, so switching back shows its data as it
  // was, with nothing read again; it is made anew only when its page part itself changes
  function stageBox(id, p) {
    if (!A.stage) A.stage = h("div", { class: "col addonstage" });
    if (!A.stage.isConnected && D.el.main && D.el.main.parentNode) D.el.main.after(A.stage);
    let b = A.boxes.get(id);
    const key = p.name + "\n" + p.pass + "\n" + p.html;
    if (b && b.key === key) return b;
    if (b) { b.box.remove(); A.frames.delete(b.frame); }
    const f = frame(p);
    b = { key, frame: f, box: h("div", { class: "addonbox", "data-addon": id, hidden: true }, f) };
    A.boxes.set(id, b); A.stage.append(b.box);
    return b;
  }
  function shown(sec) { for (const [id, b] of A.boxes) b.box.hidden = sec !== ADDS + id; }
  // row 270: the rules made in this add-on's section that wait for the user, each with its Approve and Cancel, drawn here and on no card
  async function drawRules() {
    const x = A.rules; if (!x) return;
    const r = await desk.data("rules", { book: true });
    if (x !== A.rules || !x.box.isConnected) return;
    if (x.box.contains(document.activeElement) && document.activeElement.matches("textarea, input[type=text]")) return;      // the user is typing
    const mine = ((r && r.rules) || []).filter((q) => q.state === "proposed" && q.place && String(q.place.addon) === String(x.id));
    x.box.replaceChildren(...mine.map((q) => (D.ruleAsk ? D.ruleAsk(q) : h("p", {}, String(q.when || "")))));
  }
  // each add-on that is on adds exactly one section button, before Settings, named as the user calls it; its parts never get one (row 255); one
  // in building mode has its section from its first moment (row 316)
  function nav(r) {
    for (const b of [...D.el.nav.querySelectorAll('[data-sec^="' + ADDS + '"]')]) b.remove();
    for (const k of Object.keys(D.sections)) if (k.startsWith(ADDS)) delete D.sections[k];
    const before = D.el.nav.querySelector('[data-sec="settings"]');
    const list = (r.addons || []).filter((a) => paged(a) || building(a.id)).map((a) => ({ id: a.id, title: (building(a.id) || {}).title || a.title }));
    for (const b of r.building || []) if (!list.some((x) => x.id === b.id)) list.push({ id: b.id, title: b.title });
    for (const a of list) {
      const id = ADDS + a.id;
      D.sections[id] = { show: (el) => page(el, a.id) };
      D.el.nav.insertBefore(h("button", { type: "button", class: "btn" + (D.section === id ? " on" : ""), "data-sec": id, on: { click: () => D.go(id) } }, a.title), before);
    }
    if (A.want && D.sections[A.want]) { D.go(A.want); A.want = null; }
    else if (D.section && D.section.startsWith(ADDS) && !D.sections[D.section]) D.go("cards");      // its add-on is gone; one still there stays as it is (rows 268, 272)
  }

  // grew: the add-on whose builder just answered (row 316): its frame is made anew and its section drawn again, so it grows in front of the user
  async function load(grew) {
    const r = await desk.data("additions", {});
    if (D.bad(r) || (JSON.stringify(r) === A.was && grew == null)) return;
    A.was = JSON.stringify(r); A.r = r;
    let css = document.getElementById("mystyle");
    if (!css) { css = h("style", { id: "mystyle" }); document.head.append(css); }
    css.textContent = r.style || "";
    if (grew != null && A.boxes.has(grew)) { const b = A.boxes.get(grew); b.box.remove(); A.frames.delete(b.frame); A.boxes.delete(grew); }
    for (const [id, b] of [...A.boxes]) {                  // row 272: a kept frame is made anew only when its page part changed, and goes with its add-on
      const a = (r.addons || []).find((x) => x.id === id), p = a && a.on && a.page ? (r.pieces || []).find((x) => x.name === a.page) : null;
      if (p) stageBox(id, p); else { b.box.remove(); A.frames.delete(b.frame); A.boxes.delete(id); }
    }
    shown(D.section);
    nav(r);
    if (grew != null && D.section === ADDS + grew && D.sections[D.section] && D.el.main) page(D.el.main, grew);
    if (A.list && A.list.isConnected) draw(A.list, r);
    if (A.lines && A.lines.isConnected) draw(A.lines, r, true);
  }
  addEventListener("message", async (e) => {
    const f = [...A.frames.keys()].find((x) => x.contentWindow === e.source), d = e.data || {};
    if (!f) return;
    // its connection, answered in the page; row 274: {do: "any job"} hands the assistant any job, run with every tool Claude has (a {use} from a page with
    // no connection is the same), answered the same way
    if (d.act && typeof d.act === "object") { offer(f, d); return; }          // rows 305 and 306
    const job = typeof d.do === "string" ? d.do : typeof d.use === "string" ? d.use : null;
    if (job !== null) {
      if (!job.trim()) { tell(f, { answer: { ask: String(d.ask || ""), state: "failed", ok: false, words: "There is nothing to do." } }); return; }
      // row 294: any connection it names, else every one its add-on uses (row 314); never a cut of its words (row 292)
      const own = String(A.conn.get(f) || "").trim();
      const ask = String(d.ask || "").slice(0, 80) || String(Date.now()), conn = typeof d.do === "string" ? null : typeof d.connector === "string" && d.connector ? d.connector : own;
      const r = await door(f, "apptools", Object.assign({ op: "use", task: job, ask }, conn ? { connector: conn } : {}));
      if (r && r.queued != null) { tell(f, { queued: { ask: r.ask } }); follow(f, r.ask); }
      else tell(f, { answer: { ask, state: "failed", ok: false, words: "It could not be asked: " + D.why(r) } });
      return;
    }
    if (typeof d.last === "string") {
      const r = await door(f, "apptools", { op: "answer", ask: d.last.slice(0, 80) });
      tell(f, { answer: Object.assign({ ask: d.last }, r || { state: null }) });
      if (r && (r.state === "waiting" || r.state === "allow")) follow(f, d.last);
      return;
    }
    // row 272: the add-on's own store in the assistant: postMessage({keep: "key", value}) saves, postMessage({kept: "key"}) reads; answered as
    // {kept: {key, value, at, ok}}. It lasts across switches, reloads and restarts, and is given back at the frame's start as window.addonKept.
    if (typeof d.keep === "string" && d.keep) {
      const r = await door(f, "keep", { op: "put", key: d.keep.slice(0, 80), value: d.value === undefined ? null : d.value });
      tell(f, { kept: { key: d.keep, ok: !!(r && r.kept), why: r && r.kept ? undefined : D.why(r) } });
      return;
    }
    if (typeof d.kept === "string" && d.kept) {
      const r = await door(f, "keep", { op: "get", key: d.kept.slice(0, 80) });
      tell(f, { kept: Object.assign({ key: d.kept, ok: !!r && r.ok !== false }, r || {}) });
      return;
    }
    // row 274: postMessage({run: "now"}) starts its own add-on's timed part now (or {run: "now", part: its name}); {run: "state"} reads how its last
    // run went. Answered {ran: {name, state, started, ended, ok, words, why}}: first running, then done or failed when it ends
    if (d.run === "now" || d.run === "state") {
      const args = Object.assign({ op: d.run }, typeof d.part === "string" && d.part ? { name: d.part.slice(0, 80) } : {});
      const r = await door(f, "run", args);
      tell(f, { ran: r || { state: "failed", ok: false, why: "The assistant did not answer." } });
      if (r && r.state === "running") running(f, args.name);
      return;
    }
    const words = d.ask;
    if (typeof words !== "string" || !words.trim()) return;
    let r;
    try { r = await (await fetch("/door", { method: "POST", headers: { "Content-Type": "application/json", "X-Desk-Pass": A.frames.get(f) }, body: JSON.stringify({ tool: "ask", args: { request: words } }) })).json(); } catch (x) { r = null; }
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
      // rows 315 and 318: every add-on has the same three buttons, Change, its own Settings and Remove; one that cannot be used on it is greyed out
      // with a plain hint. Change opens its section in building mode, where it is talked over with its builder.
      const grey = (face, hint) => { const x = h("button", { type: "button", class: "btn sm", disabled: true, title: hint, "aria-label": face + ": " + hint }, face); return x; };
      const c = lines ? null : a.official || a.id == null ? grey("Change", "Ready-made add-ons come with updates and are not changed here.") :
        D.onceButton("Change", () => changeOne(a), { cls: "sm", title: "Opens " + name + "'s section in building mode: talk over what to change in its chat, and it is changed in front of you." });
      const s = lines ? null : !a.settings || a.id == null ? grey("Settings", "It has no settings of its own.") :
        D.button("Settings", () => settingsGo(a.id), "sm", "Opens " + name + "'s own settings in its section.");
      const rm = b || (lines ? null : grey("Remove", "Ready-made add-ons are switched off here, not removed."));
      const line = h("div", { class: "row hideline", "data-addon": a.id == null ? "" : String(a.id) }, h("span", { class: "grow" }, name, a.says ? h("p", { class: "small" }, a.says) : null,
        !a.why_off ? null : h("p", { class: "small" }, (a.on ? "Part of it stopped: " : "Switched off: ") + a.why_off)), h("label", { class: "tick" }, i, "On"), c, s, rm, said);
      return [line];
    };
    if (lines) {
      const mine = r.list.filter((a) => a.kind === "brief");
      el.hidden = !mine.length;                                // shown apart from the rules, and only while there are any (decision 159)
      el.replaceChildren(h("h2", {}, "Your added instructions"), h("p", { class: "small" }, "Older instructions added to the assistant before rules could do this. They are not rules: each is on until you remove it."), ...mine.flatMap(one));
      return;
    }
    const all = Array.isArray(r.addons) ? r.addons : [], ready = all.filter((a) => a.official), own = all.filter((a) => !a.official);
    el.replaceChildren(
      h("h3", {}, "Ready-made add-ons"), ...(ready.length ? ready.flatMap(one) : [h("p", { class: "small" }, "None yet. They come with updates.")]),
      h("h3", {}, "Your own add-ons"), ...(own.length ? own.flatMap(one) : [h("p", { class: "small" }, "None yet.")]),
      h("div", { class: "row" }, D.onceButton("Add an add-on", () => addOne(), { cls: "main", title: "Opens a new, empty add-on section in building mode, where you and its builder work out what it should do." })));
  }
  // rows 316 and 318: Add an add-on and Change open the add-on's own section in building mode; nothing else starts or changes one
  async function opened(r) {
    if (r && r.addon != null && r.building) { A.want = ADDS + r.addon; A.was = ""; await load(); return r; }
    return null;
  }
  async function addOne() {
    const r = await desk.press("addon_new", {});
    if (await opened(r)) return r;
    if (r && r.repeat) return r;
    return { ok: false, why: "The new add-on could not be opened: " + D.why(r) };
  }
  async function changeOne(a) {
    const r = await desk.press("addon_change", { addon: a.id });
    if (await opened(r)) return r;
    if (r && r.repeat) return r;
    return { ok: false, why: "It could not be opened for a change: " + D.why(r) };
  }
  // Cancel while building (row 316): one Remove takes off what was built, or puts a changed add-on back as it was
  async function cancelOne(id) {
    const r = await desk.press("addon_remove", { addon: id });
    if (r && r.undone) { A.was = ""; await load(); return r; }
    if (r && r.repeat) return r;
    return { ok: false, why: "Not cancelled: " + D.why(r) };
  }
  // row 315: Settings' button for an add-on's own settings: its section, then its frame told {settings: true}
  function settingsGo(id) { A.settings = id; if (D.section === ADDS + id && D.el.main) page(D.el.main, id); else D.go(ADDS + id); }
  D.additions = {
    start() {
      const want = decodeURIComponent((location.hash || "").slice(1));
      if (want.startsWith(ADDS)) A.want = want;           // a reload on an add-on's page comes back to it once its button is there
      load();
      D.listeners.push((c) => {
        if (c.addon_build != null) { load(String(c.addon_build)); return; }               // row 316: a builder turn ended; its section grows at once
        if ((c.rules || c.again) && A.rules && A.rules.box.isConnected) drawRules();     // row 270
        const b = c.addon_run && A.boxes.get(String(c.addon));                         // row 274: its timed part ended, also on its own timer
        if (b) door(b.frame, "run", { op: "state", name: c.addon_run }).then((r) => { if (r) tell(b.frame, { ran: r }); });
        if (c.addon_run) return;
        if (!c.card && !c.again) return; clearTimeout(A.timer); A.timer = setTimeout(load, 1500);      // a change card was made or undone
      });
    },
    shown,                                                // D.go: only the shown add-on's kept frame is visible (row 272)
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
