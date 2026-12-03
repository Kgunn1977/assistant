// Texts: the conversations, and one conversation. A text you write becomes a draft with a Send button, like an email.
"use strict";
(function () {
  const T = { convs: [], pictures: new Map(), current: null, root: null, loading: false };

  const outgoing = (m) => m.direction === "out";
  const PICTURE = /^image\/(png|jpe?g|gif|webp)$/i;

  // a conversation as the desk lists it: {conversation, people, subject, last, texts}
  const conv = (c) => ({ id: String(c.conversation), names: new Set(c.people || []), last: c.last || {}, title: c.subject || (c.people || []).join(", ") || "Conversation" });

  async function load(quiet) {
    if (!quiet) T.listEl.replaceChildren(D.empty("Opening your texts..."));
    const r = await desk.data("texts", {});
    if (D.bad(r) || !Array.isArray(r)) {
      T.listEl.replaceChildren(D.empty(Array.isArray(r) ? "" : D.why(r)));
      return;
    }
    T.convs = r.map(conv);
    drawConvs();
    if (T.current) openConv(T.current, true);
  }

  function drawConvs() {
    if (!T.convs.length) { T.listEl.replaceChildren(D.empty("No texts yet. If your phone is not linked, press Link your phone above.")); return; }
    T.listEl.replaceChildren(...T.convs.slice(0, 60).map((c) => h("button", { type: "button", class: "box" + (c.id === T.current ? " on" : ""), style: "min-height:62px",
      on: { click: () => openConv(c.id) } }, D.avatar(c.title),
      h("span", { class: "grow" }, h("b", { style: "color:var(--fg)" }, c.title), h("br"), String(c.last.body || "").slice(0, 60)))));
  }

  // keepPlace: a live update; the thread is redrawn where it is, and the typed words stay
  async function openConv(id, keepPlace) {
    T.current = id;
    const c = T.convs.find((x) => x.id === id);
    if (!c) { T.threadEl.replaceChildren(D.empty("Pick a conversation.")); return; }
    drawConvs();
    const msgs = await desk.data("texts", { conversation: id });          // oldest first
    if (T.current !== id) return;
    if (!Array.isArray(msgs)) { T.threadEl.replaceChildren(D.empty(D.why(msgs))); return; }
    const box = T.draftBox && T.draftBox.dataset.conv === id ? T.draftBox : null;
    const field = T.field && T.field.dataset.conv === id ? T.field : null;
    const oldTop = T.threadEl.querySelector(".thread");
    const atEnd = !oldTop || oldTop.scrollTop + oldTop.clientHeight >= oldTop.scrollHeight - 8;
    const prevTop = oldTop ? oldTop.scrollTop : 0;
    const thread_ = h("div", { class: "thread" }, msgs.slice(-80).map((m) => bubble(m)));
    T.field = field || h("input", { type: "text", "data-conv": id, placeholder: "Text " + c.title });
    T.draftBox = box || h("div", { "data-conv": id });
    const send = h("button", { type: "button", class: "btn main", on: { click: () => draft(c, T.field) } }, "Send");
    T.threadEl.replaceChildren(h("h3", {}, c.title), thread_, T.draftBox,
      h("form", { class: "bar", on: { submit: (e) => { e.preventDefault(); draft(c, T.field); } } },
        h("label", { class: "grow" }, h("span", { class: "vh" }, "Text to " + c.title), T.field), send));
    thread_.scrollTop = keepPlace && !atEnd ? prevTop : thread_.scrollHeight;
    if (!keepPlace && innerWidth <= 600) T.threadEl.scrollIntoView({ block: "start" });   // on a phone the conversation is below the list
  }

  function bubble(m) {
    const kids = [h("div", {}, m.body || (m.attachments && m.attachments.length ? "(" + m.attachments.map((a) => a.name || "a file").join(", ") + ")" : ""))];
    if (m.attachments && m.attachments.length && m.body) kids[0].append(h("div", { class: "small" }, "With " + m.attachments.map((a) => a.name || "a file").join(", ")));
    for (const a of m.attachments || []) if (PICTURE.test(a.mime || "")) kids.push(picture(m, a));
    if (D.settings.card_button !== false) {
      kids.push(h("button", { type: "button", class: "btn", title: "I make a card from this text.", on: { click: async () => {
        D.cardMade(await desk.press("open_card", { channel: "text", message_id: m.message_id, thread: m.thread }));
      } } }, "Card"));
    }
    return h("div", { class: "bub" + (outgoing(m) ? " me" : ""), title: D.when(m.date, true) }, kids);
  }

  // a picture that came with a text: fetched once, when it comes near the screen (never dozens in one burst)
  function picture(m, a) {
    const img = h("img", { alt: a.name || "picture", style: "max-width:100%;max-height:320px;border-radius:10px;min-height:24px" });
    const get = async () => {
      const key = m.id + "|" + a.id;
      if (!T.pictures.has(key)) {
        const r = await desk.data("texts file", { text: m.id, file: a.id });
        if (D.bad(r) || !r.data_b64) { img.replaceWith(h("span", { class: "small" }, "The picture could not be shown.")); return; }
        T.pictures.set(key, "data:" + a.mime + ";base64," + r.data_b64);
        if (T.pictures.size > 60) T.pictures.delete(T.pictures.keys().next().value);
      }
      img.src = T.pictures.get(key);
    };
    const seen = new IntersectionObserver((es) => { if (es.some((e) => e.isIntersecting)) { seen.disconnect(); get(); } });
    seen.observe(img);
    return img;
  }

  async function draft(c, field) {
    const words = field.value.trim();
    if (!words) { D.note("Write the text first."); return; }
    const to = c.names.size ? [...c.names][0] : "";
    const r = await desk.press("draft", { draft: { kind: "text", conversation: c.id, to: to ? [to] : [], body: words } });
    if (!r || D.bad(r) || r.drafted === false || r.drafted === undefined) { D.note("", true); D.noDraft(D.el.note, r); return; }
    await D.loadDrafts();
    const d = D.M.drafts.find((x) => String(x.id) === String(r.drafted));
    if (!d) { D.note("The draft was made, but the desk did not list it."); return; }
    field.value = "";
    D.note("");
    T.draftBox.replaceChildren(D.draftView(d, () => T.draftBox.replaceChildren()));
  }

  // ---- linking the phone: the sign-in request copied from a private Firefox window, then the emoji on the phone
  const SIGN_IN = "accounts.google.com/AccountChooser?continue=https://messages.google.com/web/config";
  const STEPS = [
    "Open Firefox and press Ctrl+Shift+P. A private window opens.",
    ["In that window, type this address and press Enter: ", SIGN_IN],
    "Sign in with the Google account that Google Messages on your phone uses. A page of text opens; that is right. Go to no other page in that window.",
    "Press F12. In the panel that opens, click Network, then load the page again with the F5 key.",
    "In the list, right-click the line named config. Choose Copy Value, then Copy as cURL (POSIX).",
    "Click in the box below, press Ctrl+V, then press Hand over the sign-in.",
    "Close the private window with its X. Do not sign out of Google there: that would end this sign-in too.",
    "An emoji shows here. Tap the same one in Google Messages on your phone."];

  // after the emoji: asks the desk every 3 seconds whether the phone is linked, for 3 minutes, as long as the emoji is on the page; then says what is wrong
  async function waitLinked(status, said) {
    const end = Date.now() + 180000;
    for (;;) {
      await new Promise((r) => setTimeout(r, 3000));
      if (!said.isConnected) return;
      const s = await desk.data("texts status", {});
      if (s && s.ok) { status.replaceChildren(h("p", {}, "Your phone is linked.")); load(); return; }
      if (Date.now() > end) { said.textContent = "Not linked yet. " + ((s && (s.say || s.why)) || "The desk did not answer."); return; }
    }
  }

  function linkPhone() {
    T.current = null;                                                     // a live update leaves this open
    drawConvs();
    if (!["127.0.0.1", "localhost", "[::1]"].includes(location.hostname)) {
      T.threadEl.replaceChildren(h("h3", {}, "Link your phone"), h("p", {}, "This is done on the computer your desk runs on. Open your desk there and press Link your phone in Texts."));
      return;
    }
    const box = h("textarea", { autocomplete: "off", spellcheck: "false", placeholder: "Paste here" });
    const status = h("div", { role: "status" });
    const go = h("button", { type: "button", class: "btn main", on: { click: async () => {
      const request = box.value.trim();
      if (!request) { status.textContent = "Paste what you copied first."; return; }
      go.disabled = true; box.value = ""; status.textContent = "Signing in. This can take 2 minutes.";
      const r = await desk.press("pair_phone", { request });
      go.disabled = false;
      if (!r || !r.ok) { status.textContent = (r && r.error) || D.why(r); return; }
      const said = h("p", {}, "Your texts show here once your phone is linked.");
      status.replaceChildren(h("p", {}, "Google Messages on your phone now shows a few emoji. Tap the one that matches:"), h("p", { style: "font-size:56px;margin:8px 0" }, r.emoji || "(none was given)"), said);
      waitLinked(status, said);
    } } }, "Hand over the sign-in");
    T.threadEl.replaceChildren(h("h3", {}, "Link your phone"),
      h("ol", { class: "col", style: "gap:8px;padding-left:22px" }, STEPS.map((s) => h("li", {}, Array.isArray(s) ? [s[0], h("code", { style: "overflow-wrap:anywhere" }, s[1])] : s))),
      h("label", {}, "What you copied", box), h("div", { class: "row" }, go), status);
    T.threadEl.scrollIntoView({ block: "start" });                        // on a phone-wide page it is under the list
  }

  function show(el) {
    T.root = el;
    T.listEl = h("nav", { class: "glass side col convs", "aria-label": "Text conversations", style: "flex-basis:300px;padding:12px;gap:8px" });
    T.threadEl = h("div", { class: "glass main col", style: "gap:14px;padding:20px" }, D.empty("Pick a conversation."));
    el.append(h("section", { class: "sec" }, h("div", { class: "sec-h" }, h("button", { type: "button" }, "Texts"),
      h("button", { type: "button", class: "btn", title: "Links your phone so texts show here.", on: { click: linkPhone } }, "Link your phone")),
      h("div", { class: "sec-b" }, h("div", { class: "panes" }, T.listEl, T.threadEl))));
    load();
  }

  D.sections.texts = {
    show,
    changed(changes) {
      if (changes.every((c) => c.draft !== undefined)) return;       // drafts show where they were made
      load(true);
    },
  };
  D.linkPhone = () => { D.go("texts"); linkPhone(); };
  D.openText = (id) => { T.current = id; D.go("texts"); };
})();
