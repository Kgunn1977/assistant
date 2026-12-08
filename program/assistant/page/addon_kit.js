// Row 313: the shared page parts, a small kit put inside every add-on's frame before its own page: CSS classes and a few helpers, in the look's
// variables only, with no outside address, so it follows the page's look and changes with it. Building blocks, not a template: an add-on may use
// any of them, none, or build its own in the look.
//   classes: kit-list (a list of rows), kit-item (one row: kit-what with kit-name and kit-meta, kit-acts for its buttons, a details element to
//   fold long text; kit-done dims a finished row), kit-upload (an upload box, kit-over while a file is dragged over it), kit-state with
//   kit-looking, kit-empty, kit-failed or kit-kept (looking, nothing found, failed, last kept).
//   helpers, as window.kit: row(item), list(box, items, toRow, emptyWords), state(box, kind, words), upload(box, opts), file(f), act(tool, input,
//   says, onWait), job(words, onWait), use(words, connector, onWait), keep(key, value), kept(key).
"use strict";
(function (root) {
  const CSS = [
    ".kit-list{display:flex;flex-direction:column;gap:6px;margin:0;padding:0}",
    ".kit-item{display:flex;align-items:flex-start;gap:10px;padding:8px 12px;background:var(--surface);border:1px solid var(--line);border-radius:var(--r-sm,10px)}",
    ".kit-item.kit-done{opacity:.6}",
    ".kit-what{flex:1;min-width:0}",
    ".kit-name{font-weight:600;overflow-wrap:anywhere}",
    ".kit-meta{color:var(--fg2);font-size:.9em}",
    ".kit-acts{display:flex;gap:6px;flex-wrap:wrap;align-items:center}",
    ".kit-item details{margin-top:4px}.kit-item summary{cursor:pointer;color:var(--fg2)}",
    ".kit-upload{display:block;padding:14px;border:1px dashed var(--line);border-radius:var(--r,18px);background:var(--sunk);color:var(--fg2);text-align:center;cursor:pointer}",
    ".kit-upload.kit-over{border-color:var(--accent);color:var(--fg)}",
    ".kit-upload input{display:none}",
    ".kit-state{padding:10px 12px;border-radius:var(--r-sm,10px);color:var(--fg2);background:var(--sunk)}",
    ".kit-state.kit-looking::before{content:'';display:inline-block;width:.8em;height:.8em;margin-right:.5em;vertical-align:-.1em;border:2px solid var(--line);border-top-color:var(--accent);border-radius:50%;animation:kit-turn 1s linear infinite}",
    ".kit-state.kit-failed{color:var(--warn);border:1px solid var(--warn)}",
    ".kit-state.kit-empty{font-style:italic}",
    ".kit-state.kit-kept{background:transparent;padding:2px 0;font-size:.9em}",
    "@keyframes kit-turn{to{transform:rotate(360deg)}}",
  ].join("\n");

  // runs inside the frame, before the add-on's own page; it talks to the assistant only by the frame's messages to its parent
  function inFrame() {
    var n = 0, waits = {};
    addEventListener("message", function (e) {
      var a = e.source === parent && e.data && e.data.answer;
      if (!a || !a.ask || !waits[a.ask]) return;
      var w = waits[a.ask];
      if (a.state === "allow") { if (w.wait) w.wait(a); return; }       // waits for the user's press on the assistant's own button
      delete waits[a.ask];
      w.done(a);
    });
    function send(msg, onWait) {
      var ask = "kit-" + Date.now().toString(36) + "-" + (++n);
      msg.ask = ask;
      return new Promise(function (done) { waits[ask] = { done: done, wait: onWait }; parent.postMessage(msg, "*"); });
    }
    function el(tag, cls, text) { var x = document.createElement(tag); if (cls) x.className = cls; if (text != null) x.textContent = String(text); return x; }
    var WORDS = { looking: "Looking now.", empty: "Nothing found.", failed: "It did not work.", kept: "Shown as last kept; a fresh look is on its way." };
    var kit = {
      // one row: item {name, meta, more (long text, folded), actions [{label, run, main, title}], done}
      row: function (item) {
        var r = el("div", "kit-item" + (item.done ? " kit-done" : "")), what = el("div", "kit-what"), acts = el("div", "kit-acts");
        what.append(el("div", "kit-name", item.name || ""));
        if (item.meta) what.append(el("div", "kit-meta", item.meta));
        if (item.more) { var d = el("details"); d.append(el("summary", null, "More"), el("div", null, item.more)); what.append(d); }
        (item.actions || []).forEach(function (a) {
          var b = el("button", a.main ? "main" : null, a.label); b.type = "button"; if (a.title) b.title = a.title;
          b.addEventListener("click", function () { a.run(item, b); });
          acts.append(b);
        });
        r.append(what, acts);
        return r;
      },
      // a list of rows in box; with none, the nothing-found state
      list: function (box, items, toRow, emptyWords) {
        if (!items || !items.length) { kit.state(box, "empty", emptyWords); return box; }
        var l = el("div", "kit-list");
        items.forEach(function (x) { l.append(kit.row(toRow ? toRow(x) : x)); });
        box.replaceChildren(l);
        return box;
      },
      // kind: looking, empty, failed or kept; kept is added above what box shows, the others take its place
      state: function (box, kind, words) {
        var s = el("div", "kit-state kit-" + kind, words || WORDS[kind] || ""); s.setAttribute("role", "status");
        if (kind === "kept") { var old = box.querySelector(":scope > .kit-kept"); if (old) old.remove(); box.prepend(s); } else box.replaceChildren(s);
        return s;
      },
      // a picked file as the file route takes it: {name, mime, base64} (its bytes in base64, no data: prefix)
      file: function (f) {
        return new Promise(function (ok, no) {
          var r = new FileReader();
          r.onload = function () { var u = String(r.result || ""); ok({ name: f.name, mime: f.type || "application/octet-stream", base64: u.slice(u.indexOf(",") + 1) }); };
          r.onerror = function () { no(r.error); };
          r.readAsDataURL(f);
        });
      },
      // an upload box in box: opts {label, accept, onFile(file), act(file) -> {tool, input, says}, onWait, done(answer)}; with act, each picked
      // file is offered as that act, so the user's press on the assistant's button is the OK for it
      upload: function (box, opts) {
        opts = opts || {};
        var lab = el("label", "kit-upload", opts.label || "Drop a file here, or press to pick one"), inp = el("input");
        inp.type = "file"; if (opts.accept) inp.accept = opts.accept;
        lab.append(inp);
        function take(f) {
          if (!f) return;
          kit.file(f).then(function (file) {
            if (opts.onFile) opts.onFile(file);
            if (opts.act) { var x = opts.act(file); kit.act(x.tool, x.input, x.says, opts.onWait).then(function (a) { if (opts.done) opts.done(a); }); }
          });
        }
        inp.addEventListener("change", function () { take(inp.files && inp.files[0]); inp.value = ""; });
        lab.addEventListener("dragover", function (e) { e.preventDefault(); lab.classList.add("kit-over"); });
        lab.addEventListener("dragleave", function () { lab.classList.remove("kit-over"); });
        lab.addEventListener("drop", function (e) { e.preventDefault(); lab.classList.remove("kit-over"); take(e.dataTransfer && e.dataTransfer.files[0]); });
        box.append(lab);
        return lab;
      },
      act: function (tool, input, says, onWait) { return send({ act: { tool: tool, input: input || {}, says: says || "" } }, onWait); },
      job: function (words, onWait) { return send({ do: String(words) }, onWait); },
      use: function (words, connector, onWait) { var m = { use: String(words) }; if (connector) m.connector = connector; return send(m, onWait); },
      keep: function (key, value) { parent.postMessage({ keep: key, value: value }, "*"); },
      kept: function (key) { return (window.addonKept || {})[key]; },
    };
    window.kit = kit;
  }

  root.addonKit = { css: CSS, js: "(" + inFrame.toString() + ")();" };
})(typeof window !== "undefined" ? window : globalThis);
