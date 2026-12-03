// Your additions: your style sheet, loaded last; your page pieces, each in its own frame with another origin; and the list with Undo, in Settings.
// A piece can only ask: parent.postMessage({ask: "words"}, "*"). The words go to the main session and the answer shows in the chat. It never presses.
"use strict";
(function () {
  const A = { was: "", box: null, frames: new Map(), timer: null, list: null };
  const RULES = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:";      // no outside address

  async function load() {
    const r = await desk.data("additions", {});
    if (D.bad(r) || JSON.stringify(r) === A.was) return;
    A.was = JSON.stringify(r);
    let css = document.getElementById("mystyle");
    if (!css) { css = h("style", { id: "mystyle" }); document.head.append(css); }
    css.textContent = r.style || "";
    if (!A.box) { A.box = h("div", { class: "col", style: "gap:20px" }); D.el.main.after(A.box); }
    A.frames.clear();
    A.box.replaceChildren(...(r.pieces || []).map((p) => {
      const f = h("iframe", { class: "mailframe", title: p.name, sandbox: "allow-scripts", referrerpolicy: "no-referrer" });
      f.srcdoc = '<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="' + RULES + '">' + p.html;
      A.frames.set(f, p.pass);
      return h("section", { class: "glass", "aria-label": p.name }, f);
    }));
    if (A.list && A.list.isConnected) draw(A.list, r);
  }
  addEventListener("message", async (e) => {
    const f = [...A.frames.keys()].find((x) => x.contentWindow === e.source), words = e.data && e.data.ask;
    if (!f || typeof words !== "string" || !words.trim()) return;
    let r;
    try { r = await (await fetch("/door", { method: "POST", headers: { "Content-Type": "application/json", "X-Desk-Pass": A.frames.get(f) }, body: JSON.stringify({ tool: "ask", args: { request: words.slice(0, 4000) } }) })).json(); } catch (x) { r = null; }
    D.note(r && r.asked ? "Your page piece asked. The answer comes in the chat." : "Your page piece could not ask: " + D.why(r), !(r && r.asked));
  });

  function draw(el, r) {
    if (D.bad(r) || !Array.isArray(r.list)) { el.replaceChildren(h("p", {}, "Your additions could not be read. " + D.why(r))); return; }
    el.replaceChildren(...(r.list.length ? r.list.map((a) => {
      const said = h("span", { class: "small", role: "status" }), b = D.button("Undo", async () => {
        b.disabled = true;
        const x = await desk.press("change_undo", { change: a.change });
        if (x && x.undone) load(); else { b.disabled = false; said.textContent = "Not undone: " + D.why(x); }
      }, "sm", "Puts back what was there before this change.");
      return h("div", { class: "row hideline" }, h("span", { class: "grow" }, a.name + " (" + a.kind + ")", a.says ? h("p", { class: "small" }, a.says) : null,
        a.on ? null : h("p", { class: "small" }, "Switched off: " + a.why_off)), b, said);
    }) : [h("p", { class: "small" }, "None. Ask for one in the chat at the top.")]));
  }
  D.additions = {
    start() {
      load();
      D.listeners.push((c) => { if (!c.card && !c.again) return; clearTimeout(A.timer); A.timer = setTimeout(load, 1500); });      // a change card was made or undone
    },
    async show(el) { A.list = el; draw(el, await desk.data("additions", {})); },
  };
})();
