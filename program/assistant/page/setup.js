// The first-run steps, one at a time, as assistant\setup.py gives them: what to do, the boxes, the buttons, and the proof of each step that is done.
"use strict";
(function () {
  const S = { box: null, step: null, timer: 0 };

  function fieldView(f, inputs) {
    const i = f.kind === "choice" ? h("select", {}, (f.options || []).some((o) => o.value === f.value) ? null : h("option", { value: "" }, "Pick one"), (f.options || []).map((o) => h("option", { value: o.value, selected: o.value === f.value }, o.label)))
      : f.kind === "long" ? h("textarea", { rows: 3, class: "short", autocomplete: "off", spellcheck: "false" }) : h("input", { type: f.kind === "tick" ? "checkbox" : f.kind === "password" ? "password" : "text", autocomplete: "off" });
    if (f.kind === "tick") i.checked = !!f.value; else if (f.kind !== "choice") i.value = f.value == null ? "" : f.value;
    inputs[f.name] = () => (f.kind === "tick" ? i.checked : i.value);
    return f.kind === "tick" ? h("label", { class: "tick" }, i, f.label) : h("label", { class: "small" }, f.label, i);
  }

  function draw(r) {
    if (D.bad(r) || !Array.isArray(r.steps)) { S.box.replaceChildren(D.empty("The setup steps could not be read. " + D.why(r))); return; }
    const c = r.card, inputs = {}, said = h("span", { class: "small", role: "status" }), n = c ? r.steps.findIndex((s) => s.step === c.step) + 1 : 0;
    S.step = r.step;
    const done = r.steps.filter((s) => s.state === "done" || s.state === "skipped"), next = r.steps.filter((s) => s.state === "next");
    const small = (s) => h("div", { class: "sunk" }, h("span", { class: "tag" + (s.state === "done" ? " fyi" : "") }, s.state === "done" ? "Finished" : s.state === "skipped" ? "Skipped" : "Not started"), " ", h("b", {}, s.title), s.proof ? h("p", { class: "small" }, s.proof) : null,
      s.state === "skipped" ? D.button("Do this step", async () => { const x = await desk.press("setup", { step: s.step, given: { back: true } }); if (D.bad(x)) D.note(D.why(x)); else draw(x); }, "sm") : null);
    const buttons = c ? (c.buttons || []).map((b, k) => D.button(b.face, async () => {
      const given = {}; Object.keys(inputs).forEach((x) => { given[x] = inputs[x](); }); Object.assign(given, b.given || {});
      buttons.forEach((x) => { x.disabled = true; }); said.textContent = "Working on it. This can take a minute or two.";
      const x = await desk.press("setup", { step: c.step, given });
      if (D.bad(x)) { buttons.forEach((y) => { y.disabled = false; }); said.textContent = D.why(x); return; }
      draw(x);
    }, k ? "" : "main")) : [];
    S.box.replaceChildren(...[
      !c ? h("div", { class: "sunk" }, h("h3", {}, "Go back to the Assistant session in Claude now."),
        h("p", {}, "Setup is not finished on this page: the phone and the first card are still done there, in the chat.")) : null,
      r.finished ? h("div", { class: "sunk" }, h("h3", {}, "Setup is finished."), h("p", {}, "Your cards come in under Cards, newest first."), D.button("Show the cards", () => D.go("cards"), "main")) : null,
      r.waiting ? h("div", { class: "sunk" }, h("h3", {}, "Still at work"), h("p", {}, r.waiting)) : null,
      ...done.map(small),
      c ? h("article", { class: "glass open" }, h("div", { class: "row" }, h("span", { class: "tag need" }, "Needs you"), h("span", { class: "small push" }, "Step " + n + " of " + r.steps.length)), h("h2", {}, c.title),
        (c.says || []).map((s) => h("p", {}, s)), (c.commands || []).map((x) => h("div", { class: "col", style: "gap:4px" }, h("span", { class: "small" }, x.for), h("div", { class: "bar" }, h("code", { class: "cmd" }, x.text), copy(x.text)))),
        c.emoji ? h("p", { style: "font-size:56px" }, c.emoji) : null, (c.fields || []).map((f) => fieldView(f, inputs)), c.why ? h("p", { class: "note bad", role: "alert" }, c.why) : null, h("div", { class: "row" }, buttons, said)) : null,
      ...next.map(small)].filter(Boolean));
    if (buttons.length) {                                                      // one question at a time: Enter in a one-line box presses the first button
      const area = c.step === "you" && String(((c.buttons[0] || {}).given || {}).q || "").startsWith("box:");   // the area question: Enter only with words in the box
      S.box.querySelectorAll("article input[type=text]").forEach((i) => { i.onkeydown = (e) => { if (e.key === "Enter" && !buttons[0].disabled && !(area && !i.value.trim())) { e.preventDefault(); buttons[0].click(); } }; });
      const first = S.box.querySelector("article input, article textarea, article select");
      if (first && c && c.step === "you") first.focus();
    }
    clearTimeout(S.timer);
    if (!c && !r.finished) S.timer = setTimeout(load, 5000);                 // the fetch goes on by itself; look again
  }
  function copy(text) {
    const b = D.button("Copy", async () => { try { await navigator.clipboard.writeText(text); b.textContent = "Copied"; } catch (e) { b.textContent = "Select it and press Ctrl+C"; } }, "sm");
    return b;
  }
  async function load() {
    const box = S.box, r = await desk.data("setup", {});
    if (box === S.box && box.isConnected) draw(r);
  }
  D.sections.setup = {
    show(el) { S.box = h("div", { class: "col", style: "gap:12px" }, D.empty("Reading the steps.")); D.frame(el, "Setup", S.box); load(); },
    changed() { if (S.step === null) load(); },
  };
})();
