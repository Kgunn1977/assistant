// Texts: the conversations, and one conversation. A text you write is sent by one press of Send, never a draft.
"use strict";
(function () {
  const T = { convs: [], pictures: new Map(), current: null, root: null, loading: false };

  const outgoing = (m) => m.direction === "out";
  const PICTURE = /^image\/(png|jpe?g|gif|webp)$/i;

  // a conversation as the desk lists it: {conversation, people, subject, last, texts}
  const conv = (c) => ({ id: String(c.conversation), names: new Set(c.people || []), title: c.subject || (c.people || []).join(", ") || "Conversation" });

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
    // each row: the conversation's name only, no message words (decision 107)
    T.listEl.replaceChildren(...T.convs.slice(0, 60).map((c) => h("button", { type: "button", class: "box" + (c.id === T.current ? " on" : ""),
      on: { click: () => { T.mark = null; openConv(c.id); } } }, D.avatar(c.title), h("span", { class: "grow" }, h("b", { style: "color:var(--fg)" }, c.title)))));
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
    const field = T.field && T.field.dataset.conv === id ? T.field : null;
    const oldTop = T.threadEl.querySelector(".thread");
    const atEnd = !oldTop || oldTop.scrollTop + oldTop.clientHeight >= oldTop.scrollHeight - 8;
    const prevTop = oldTop ? oldTop.scrollTop : 0;
    const at = T.mark ? msgs.findIndex((m) => m.message_id === T.mark) : -1;      // a text a card named: shown even when older than the last 80
    const thread_ = h("div", { class: "thread" }, msgs.slice(at < 0 ? -80 : Math.min(at, Math.max(0, msgs.length - 80))).map((m) => bubble(m)));
    T.field = field || h("input", { type: "text", "data-conv": id, placeholder: "Text " + c.title });
    const go = h("button", { type: "submit", class: "btn main" }, "Send");
    T.threadEl.replaceChildren(h("h3", {}, c.title), thread_,
      h("form", { class: "bar", on: { submit: (e) => { e.preventDefault(); send(c, T.field, go); } } },
        h("label", { class: "grow" }, h("span", { class: "vh" }, "Text to " + c.title), T.field), go));
    thread_.scrollTop = keepPlace && !atEnd ? prevTop : thread_.scrollHeight;
    const hit = T.goMark && thread_.querySelector(".bub.hit");
    if (hit) { T.goMark = false; thread_.scrollTop += hit.getBoundingClientRect().top - thread_.getBoundingClientRect().top - (thread_.clientHeight - hit.offsetHeight) / 2; }   // once, as it opens
    if ((!keepPlace || hit) && innerWidth <= 600) T.threadEl.scrollIntoView({ block: "start" });   // on a phone the conversation is below the list
  }

  function bubble(m) {
    // one bubble: the words, then each picture under them, never beside them; files that are not pictures are named
    const files = m.attachments || [], pics = files.filter((a) => PICTURE.test(a.mime || "")), others = files.filter((a) => !PICTURE.test(a.mime || ""));
    const body = h("div", { class: "col", style: "gap:8px;min-width:0" }, m.body ? h("div", {}, m.body) : null,
      others.length ? h("div", { class: "small" }, m.body ? "With " : "", others.map((a, i) => [i ? ", " : "", fileLink(m, a)])) : null,
      pics.map((a) => picture(m, a)));
    const kids = [body];
    if (D.settings.card_button !== false) {
      kids.push(D.cardButton("text:" + m.message_id, "I make a card from this text.", () => ({ channel: "text", message_id: m.message_id, thread: m.thread })));
    }
    const hit = !!T.mark && m.message_id === T.mark;                      // the text a card is about (decision 170)
    return h("div", { class: "bub" + (outgoing(m) ? " me" : "") + (hit ? " hit" : ""), title: D.when(m.date, true), ...(hit ? { "aria-current": "true" } : {}) }, kids);
  }

  // row 308: a file that came with a text is a link with its name; it opens the whole file in a tab of its own, fetched when pressed
  function fileLink(m, a) {
    const name = a.name || "a file";
    return h("a", { href: "#", class: "doclink", title: "Opens " + name + " in a new tab.", on: { click: async (e) => {
      e.preventDefault();
      const tab = window.open("", "_blank");                 // opened at the press, so the browser lets it; filled once the file is read
      const r = await desk.data("texts file", { text: m.id, file: a.id });
      if (D.bad(r) || !r.data_b64) { if (tab) tab.close(); D.note(name + " could not be opened. " + D.why(r), true); return; }
      const bytes = Uint8Array.from(atob(r.data_b64), (c) => c.charCodeAt(0));
      const url = URL.createObjectURL(new Blob([bytes], { type: a.mime || "application/octet-stream" }));
      if (tab) { tab.opener = null; tab.location.href = url; } else window.open(url, "_blank", "noopener");
    } } }, name);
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

  // one press of Send sends the text: the recipient and the words exactly as on the screen go to the gate's Send; never a draft (note 39)
  async function send(c, field, btn) {
    const words = field.value;
    if (!words.trim()) { D.note("Write the text first."); return; }
    if (btn.disabled) return;
    const to = c.names.size ? [...c.names][0] : "";
    btn.disabled = true; btn.hidden = true;                             // row 263: gone while it sends
    const r = await desk.press("send_text", { conversation: c.id, to: to ? [to] : [], body: words });
    btn.disabled = false; btn.hidden = false;
    if (!r || D.bad(r) || !r.sent) {                                    // the words stay in the box, with the reason
      if (r && r.offer) { D.note("", true); D.noDraft(D.el.note, r); } else D.note("The text was not sent: " + ((r && r.why) || D.why(r)), true);
      return;
    }
    if (field.value === words) field.value = "";
    D.note("");
    if (T.current === c.id) openConv(c.id, true);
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
      if (Date.now() > end) { said.textContent = "Not linked yet. " + ((s && (s.say || s.why)) || "The assistant did not answer."); return; }
    }
  }

  function linkPhone() {
    T.current = null;                                                     // a live update leaves this open
    drawConvs();
    if (!["127.0.0.1", "localhost", "[::1]"].includes(location.hostname)) {
      T.threadEl.replaceChildren(h("h3", {}, "Link your phone"), h("p", {}, "This is done on the computer your assistant runs on. Open your assistant there and press Link your phone in Texts."));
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
  // decision 183: a whole text conversation drawn on a card, as the Texts tab draws it, with its own Send
  D.textThread = async (box, id) => {
    box.replaceChildren(D.empty("Reading the conversation."));
    const [all, msgs] = await Promise.all([desk.data("texts", {}), desk.data("texts", { conversation: id })]);
    const c = Array.isArray(all) ? all.map(conv).find((x) => x.id === String(id)) : null;
    if (!c || !Array.isArray(msgs)) { box.replaceChildren(D.empty("This conversation could not be read. " + (Array.isArray(msgs) && !c ? "It is not in your texts." : D.why(msgs)))); return; }
    const field = h("input", { type: "text", placeholder: "Text " + c.title }), go = h("button", { type: "submit", class: "btn main" }, "Send");
    const thread = h("div", { class: "thread" }, msgs.slice(-40).map((m) => bubble(m)));
    box.replaceChildren(h("h3", {}, c.title), thread, h("form", { class: "bar", on: { submit: async (e) => { e.preventDefault(); await send(c, field, go); if (!field.value) D.textThread(box, id); } } },
      h("label", { class: "grow" }, h("span", { class: "vh" }, "Text to " + c.title), field), go));
    thread.scrollTop = thread.scrollHeight;
  };
  // a text that a card, a Background line or a search names: its whole conversation opens in Texts, scrolled to that text and marked (decision 170).
  // thread: the conversation, when the caller knows it; else it is read from the store by the text's message_id
  D.openText = async (thread, messageId) => {
    let id = thread;
    if (id == null || id === "") {
      const r = await desk.data("addition_message", { channel: "text", message_id: messageId }), m = Array.isArray(r) ? r[0] : null;
      if (!m || m.thread == null) { D.note(Array.isArray(r) ? "That text is not in the assistant." : "That text could not be opened. " + D.why(r), true); return; }
      id = m.thread;
    }
    T.current = String(id); T.mark = messageId || null; T.goMark = !!messageId;
    D.go("texts");
  };
})();
