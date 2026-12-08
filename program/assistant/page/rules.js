// The Rule book, a section of Settings: rules waiting for a yes or no; every rule in use or switched off, folded to its name, with its switch, name, raise,
// lower, edit and delete; and the refused ones. A deleted rule is gone outright (decision 159).
"use strict";
(function () {
  const LEVELS = { 1: "Level 1, suggests", 2: "Level 2, acts and tells", 3: "Level 3, acts quietly" };
  const WORDS = [["when", "When"], ["do", "Do this"], ["because", "Because"], ["unless", "Unless"]];
  const R = { box: null, said: new Map(), open: new Set() };          // said: the last answer to a press on each rule, shown again after the redraw; open: rules unfolded
  const ACTS = /^(mark_read|mark_unread|flag|unflag|move|trash|send|hide)$/;           // what a rule can do by itself (rules.py MAY_ACT); the rest only suggests

  const channel = (c) => (!c || c === "email" ? "Email" : c === "text" ? "Texts" : String(c).replace("addition:", ""));
  const groupOf = (r) => { const c = r.categories || {}, s = (c.subjects || [])[0]; return (s && (s.name || s)) || (c.senders || [])[0] || (c.domains || [])[0] || "Everything else"; };
  // decision 180: a folded rule is its title alone: its name, or with none, what it is about (the line once drawn above it); its words only when opened
  const titleOf = (r) => { const g = String(groupOf(r)), t = String(r.name || "").trim() || (g !== "Everything else" ? g : sentence(r)); return t.length > 90 ? t.slice(0, 87).replace(/\s+\S*$/, "") + "..." : t; };
  const sentence = (r) => "When " + String(r.when || "").replace(/^when\s+/i, "").replace(/[.\s]+$/, "") + ", " + String(r.do || "").replace(/^./, (x) => x.toLowerCase()).replace(/[.\s]+$/, "") + ".";
  // what the desk answered, in plain words; only its own word for it counts as done
  function said(r, done) {
    if (D.bad(r) || r.saved === false || r.deleted === false) return "Not done: " + D.why(r);
    if (r.queued != null) return "Taken on. I check the new words against your other rules first; until then the old words stay.";
    return done;
  }

  // the four words of a rule in boxes; gives what rules.edit and rules.confirm take as text
  function wordForm(rule, go, face) {
    const f = {}, note = h("span", { class: "small", role: "status" });
    const b = D.button(face || "Save", async () => {
      const text = {}; WORDS.forEach(([k]) => { text[k] = f[k].value.trim(); });
      if (!text.when || !text.do) { note.textContent = "It needs at least When and Do this."; return; }
      b.disabled = true; note.textContent = "Saving.";
      const r = await go(text); note.textContent = said(r, "Saved.");
      if (/^Not done/.test(note.textContent)) b.disabled = false;
    }, "main");
    return h("div", { class: "sunk col" }, WORDS.map(([k, l]) => { f[k] = h("textarea", { rows: 2, class: "short" }); f[k].value = rule[k] || ""; return h("label", { class: "small" }, l, f[k]); }), h("div", { class: "row" }, b, note));
  }

  // A button made by the program says which call it is: {face, does: {call, args}}. Only these calls, each through its own press.
  const DOES = { "rules.confirm": "rule_confirm", "rules.set_level": "rule_level", "rules.check": "rule_check", "rules.edit": "rule_edit", "rules.wrong": "rule_wrong", "main.reserved": "reserved_allow",
    "changes.apply": "change_approve", "changes.undo": "change_undo", "setup.style": "style", "setup.retest": "retest", "setup.restore": "restore", "sort.new_mail": "junk_all" };
  const STATES = { in_use: "The rule is in use.", off: "Switched off.", proposed: "The rule still waits.", refused: "Refused. I do not use it.", deleted: "Deleted." };
  // gives [done or not, the words for it]
  D.did = function (r) {
    if (!r || D.bad(r) || ["saved", "done", "allowed", "made", "undone", "started", "deleted", "restored", "updating"].some((k) => r[k] === false)) return [false, "Not done: " + D.why(r)];
    if (r.state) return [true, (STATES[r.state] || r.state) + (r.queued != null ? " Your words are being checked against your other rules." : "")];
    if (r.level != null) return [true, "Saved: " + (LEVELS[r.level] || r.level) + (r.undone === null && r.why ? ". " + r.why : ".")];
    return "queued" in r ? [true, "Taken on. It goes on by itself."] : [true, "Done."];
  };
  // the buttons of a program's own question, in the Rule book and on a card
  D.programButtons = function (list, rule, card) {
    const note = h("span", { class: "small", role: "status" }), row = h("div", { class: "row" });
    list.forEach((b, n) => {
      const kind = DOES[(b.does || {}).call], args = { ...((b.does || {}).args || {}) };
      if (kind === "rule_confirm" && card != null) args.card = card;
      if (kind === "junk_all" || kind === "retest" || kind === "restore") Object.keys(args).forEach((k) => delete args[k]);
      const x = D.button(b.face, async () => {
        if (kind === "rule_confirm" && args.answer === "change") {          // his own words first
          x.disabled = true; note.before(wordForm(rule || (await ruleOf(args.rule)) || {}, (text) => desk.press("rule_confirm", { ...args, text }), "Save my words")); return;
        }
        [...row.children].forEach((k) => { k.disabled = true; }); x.hidden = true;           // row 263: the pressed answer is gone at once
        const [ok, words] = D.did(await desk.press(kind, args));
        note.textContent = words; if (!ok) { x.hidden = false; [...row.children].forEach((k) => { k.disabled = false; }); }
      }, n ? "" : "main", b.hover);
      if (!kind) { x.disabled = true; x.title = "This button is not built yet."; }
      row.append(x);
    });
    return h("div", { class: "col" }, row, note);
  };
  async function ruleOf(id) { const r = await desk.data("rules", { book: true }); return ((r && r.rules) || []).find((x) => String(x.rule) === String(id)); }

  // decision 182: a rule that waits can be changed where it is asked: a Change it beside Yes and No when its question has none, opening the same word boxes
  const CHANGE = (r) => ({ face: "Change it", hover: "Change its words. Your words are checked against your other rules, then it asks for your yes again.", does: { call: "rules.confirm", args: { rule: r.rule, answer: "change" } } });
  const withChange = (bs, r) => (bs.some((b) => (b.does || {}).call === "rules.confirm") && !bs.some((b) => ((b.does || {}).args || {}).answer === "change") ? bs.concat(CHANGE(r)) : bs);
  // a rule that waits: its words, the question on it, or where its check stands
  function ruleAsk(r, card) {
    const q = r.question, note = h("span", { class: "small", role: "status" });
    const again = r.check && r.check.state === "failed" ? D.onceButton("Try again", async () => { const x = await desk.press("rule_check", { rule: r.rule }); note.textContent = D.did(x)[1]; return x; }, { quiet: true, stay: true }) : null;
    return h("div", { class: "col" }, WORDS.filter(([k]) => r[k]).map(([k, l]) => h("div", { class: "fact" }, h("span", { class: "lab" }, l), h("p", {}, r[k]))),
      q && q.question !== "new" ? h("div", { class: "words" }, q.text || q.title || "") : null,
      q ? D.programButtons(withChange(q.buttons || [], r), r, card) : again ? h("div", { class: "row" }, "The check of this rule failed.", again, note) : h("p", {}, "It is being checked against your other rules."));
  }

  // the Rule book's whole card for a waiting rule; a card that proposed it shows the same, its presses carrying that card
  D.ruleAsk = (x, card) => h("section", { class: "glass open" }, h("div", { class: "row" }, h("span", { class: "tag need" }, "Waiting for your yes or no"), h("span", { class: "tag" }, channel(x.channel || (x.categories || {}).channel))), h("h2", {}, sentence(x)), ruleAsk(x, card));

  function ruleView(r) {
    const note = h("span", { class: "small", role: "status" }, R.said.get(r.rule) || ""), place = h("div"), level = Number(r.level) || 1, buttons = [];
    const press = (face, kind, args, done, title) => { const b = D.onceButton(face, async () => { const x = await desk.press(kind, args); note.textContent = said(x, done); R.said.set(r.rule, note.textContent); load(); return x; }, { quiet: true, title }); buttons.push(b); return b; };
    const acts = r.does && ACTS.test(r.does.type || "");          // Raise only where the rule can act
    if (r.state === "in_use") {
      const sends = r.does && /^(send|trash)$/.test(r.does.type || "") && !r.permission;
      if (level < 3 && acts && !sends) press("Raise to " + (level + 1), "rule_level", { rule: r.rule, level: level + 1 }, "Raised.", level === 1 ? "I do it and tell you each morning." : "I do it quietly from then on.");
      if (level < 3 && sends) buttons.push(D.button("Raise to " + (level + 1), () => permission(r, level + 1, place)));
      if (level > 1) press("Lower to " + (level - 1), "rule_level", { rule: r.rule, level: level - 1 }, "Lowered.", level === 2 ? "I only suggest it from then on." : "I do it and tell you each morning.");
      buttons.push(D.button("Edit", (e) => { e.target.disabled = true; place.append(wordForm(r, (text) => desk.press("rule_edit", { rule: r.rule, change: { text } }))); }));
    }
    const del = D.button("Delete", () => { del.replaceWith(press("Yes, delete it", "rule_edit", { rule: r.rule, change: { delete: true } }, "Deleted.")); });
    buttons.push(del);
    const p = r.permission, live = r.state === "in_use" || r.state === "off";
    // its switch, in the folded line: off keeps the rule but never uses it
    const sw = live ? h("input", { type: "checkbox", "aria-label": titleOf(r) + " on" }) : null;
    if (sw) {
      sw.checked = r.state === "in_use";
      sw.onchange = async () => {
        const want = sw.checked; sw.disabled = true;
        const x = await desk.press("rule_edit", { rule: r.rule, change: { on: want } });
        sw.disabled = false;
        if (x && x.state === (want ? "in_use" : "off")) { R.said.set(r.rule, want ? "On." : "Off: kept, but not used."); load(); }
        else { sw.checked = !want; note.textContent = "Not switched: " + D.why(x); }
      };
    }
    // its own name, his words
    const nm = h("input", { type: "text", class: "grow", maxlength: 80, "aria-label": "Rule name", placeholder: "A short name for this rule" });
    nm.value = r.name || "";
    const nb = D.button("Save name", async () => {
      nb.disabled = true; const x = await desk.press("rule_edit", { rule: r.rule, change: { name: nm.value.trim() } });
      note.textContent = x && "named" in x ? "Name saved." : "Not saved: " + D.why(x); R.said.set(r.rule, note.textContent); nb.disabled = false; if (x && "named" in x) load();
    }, "sm");
    const body = h("div", { class: "col" }, h("div", { class: "row" }, h("span", { class: "tag plain" }, r.state === "in_use" ? LEVELS[level] : r.state === "off" ? "Switched off, not used" : "Refused, not used"), h("span", { class: "tag" }, channel(r.channel || (r.categories || {}).channel))),
      live ? h("div", { class: "row" }, h("label", { class: "small" }, "Name"), nm, nb) : null,
      h("h3", {}, sentence(r)), h("p", { class: "small" }, [r.because && "Because " + String(r.because).replace(/^because\s+/i, "").replace(/[.\s]+$/, "") + ".", r.unless && "Unless " + String(r.unless).replace(/^unless\s+/i, "").replace(/[.\s]+$/, "") + ".", "Up " + (r.up || 0) + ", down " + (r.down || 0) + "."].filter(Boolean).join(" ")),
      p ? h("p", { class: "small" }, h("b", {}, p.kind === "trash" ? "May trash." : "May send: "), p.kind === "trash" ? "" : (p.to || []).join(", ") + (p.words ? ". Its words: " + p.words : "")) : null,
      r.state === "in_use" && r.question ? h("div", { class: "sunk col" }, h("div", { class: "pre" }, r.question.text || r.question.title || ""), D.programButtons(r.question.buttons || [], r))
        : r.change ? h("p", { class: "small" }, r.check && r.check.state === "failed" ? "The check of your new words failed. Its card has Try again." : "Your new words are being checked.") : null,
      r.ask_drop ? h("div", { class: "row" }, "It has more downs than ups. Drop it?", D.programButtons([{ face: "Drop it", does: { call: "rules.edit", args: { rule: r.rule, change: { delete: true } } } }, { face: "Keep it", does: { call: "rules.edit", args: { rule: r.rule, change: { keep: true } } } }], r)) : null,
      h("div", { class: "row" }, buttons), place, note);
    const fold = h("details", { class: "fold glass" }, h("summary", { class: "row" }, h("b", { class: "grow" }, titleOf(r)), r.state === "off" ? h("span", { class: "tag plain" }, "Off") : null,
      sw ? h("label", { class: "tick" }, sw, "On") : null), body);
    fold.open = R.open.has(String(r.rule));
    fold.addEventListener("toggle", () => { if (fold.open) R.open.add(String(r.rule)); else R.open.delete(String(r.rule)); });
    return fold;
  }
  // a rule that sends or trashes needs its own permission, with the exact words it will send shown in full
  function permission(r, level, place) {
    const x = r.does || {}, note = h("span", { class: "small", role: "status" });
    const p = x.type === "trash" ? { kind: "trash" } : { kind: "send", what: x.what, to: x.to, subject: x.subject, words: x.words, event: x.event };
    if (p.kind !== "trash") p.to = [].concat(p.to || []);
    if (p.kind !== "trash" && (!(p.words || p.event) || !p.to.length)) { place.replaceChildren(h("p", {}, "This rule has no fixed words and address to send, so it stays a suggestion.")); return; }
    const b = D.onceButton("Yes, allow this and raise to " + level, async () => { const s = await desk.press("rule_level", { rule: r.rule, level, permission: p }); note.textContent = said(s, "Allowed."); R.said.set(r.rule, note.textContent); load(); return s; }, { cls: "main", quiet: true, stay: true });
    place.replaceChildren(h("div", { class: "sunk col" }, h("b", {}, p.kind === "trash" ? "It may then put such mail in the trash by itself." : "It may then send exactly this by itself, to " + p.to.join(", ") + " only:"),
      p.kind === "trash" ? null : h("div", { class: "words" }, (x.subject ? "Subject: " + x.subject + "\n\n" : "") + (p.words || JSON.stringify(p.event, null, 1))), h("div", { class: "row" }, b, D.button("Cancel", () => place.replaceChildren()), note)));
  }

  async function load() {
    const box = R.box, r = await desk.data("rules", { book: true });
    if (!box || box !== R.box || !box.isConnected) return;                 // a rule drawn on a card, with the Rule book not open (decision 183)
    if (box.contains(document.activeElement) && document.activeElement.matches("textarea, input[type=text]")) return;          // he is typing
    if (D.bad(r) || !Array.isArray(r.rules)) { box.replaceChildren(D.empty("The rules could not be read. " + D.why(r))); return; }
    const of = (...s) => r.rules.filter((x) => s.includes(x.state)), groups = new Map();
    of("in_use", "off").forEach((x) => { const g = String(groupOf(x)); if (!groups.has(g)) groups.set(g, []); groups.get(g).push(x); });
    const more = (title, list) => (list.length ? h("details", {}, h("summary", {}, title + " (" + list.length + ")"), h("div", { class: "col" }, list.map(ruleView))) : null);
    box.replaceChildren(...[
      ...of("proposed").map((x) => D.ruleAsk(x)),
      r.rules.length ? null : D.empty("No rules yet. When your answers show a pattern, I propose a rule here and on the card."),
      h("section", { class: "glass col" }, h("h2", {}, "What the levels mean"), h("div", { class: "form" }, h("div", { class: "sunk" }, h("b", {}, LEVELS[1]), h("p", {}, "I put it on the card. You decide.")),
        h("div", { class: "sunk" }, h("b", {}, LEVELS[2]), h("p", {}, "I do it and tell you each morning.")), h("div", { class: "sunk" }, h("b", {}, LEVELS[3]), h("p", {}, "I do it. The morning summary lists it."))),
        h("p", {}, "Only you can raise a level. If you say an action was wrong, that rule goes back to level 1.")),
      [...groups.values()].flat().length ? h("section", { class: "col" }, [...groups.values()].flat().map(ruleView)) : null,
      more("Refused", of("refused", "dropped"))].filter(Boolean));
  }

  // decision 183: a rule placed on a card, drawn as the Rule book draws it: a waiting one with its question, any other opened, to work in there
  D.placeRule = (r, card) => { if (r.state === "proposed") return D.ruleAsk(r, card); const f = ruleView(r); f.open = true; return f; };

  // decision 106: the Rule book is drawn inside its Settings section; its old address (#rules) and every way to it open that section
  D.ruleBook = {
    show(el) { R.box = h("div", { class: "col", style: "gap:16px" }, D.empty("Reading the rules.")); el.replaceChildren(R.box, ...(D.additions && D.additions.lines ? [D.additions.lines()] : [])); load(); },
    changed(all) { if (R.box && R.box.isConnected && all.some((c) => c.rules || c.card != null || c.again) && !R.box.querySelector("textarea") && !(R.box.contains(document.activeElement) && document.activeElement.matches("input[type=text]"))) load(); },
  };
  D.sections.rules = { show() { D.sections.settings.open("Rule book"); } };
})();
