// Mail: mailboxes and folders, the message list by pages, an opened message in the safe layout, compose, and the drafts row.
// Everything comes from desk.data and goes out through desk.press; nothing here sends by itself.
"use strict";
(function () {
  const SPECIAL = ["drafts", "junk", "trash"];                        // listed by date through the add-on, not from the index
  const STANDARD = [["inbox", "Inbox"], ["sent", "Sent"], ["drafts", "Drafts"], ["junk", "Junk"], ["trash", "Trash"]];
  const NEVER = /^(archive|archives|all mail)$/i;
  const OPENABLE = /^(image\/(png|jpe?g|gif|webp)|application\/pdf|text\/plain)$/i;

  const M = {
    accounts: null,        // [{mailbox, name, folders}] or null when the desk gave none
    accountsWhy: "",
    mailbox: null,         // the mailbox shown (an address), or null for all
    folded: false,         // its folders folded away by a click on its label
    folder: null,          // {role, path, label}
    headers: [], next: null, loading: false,
    drafts: [],
    view: "list",          // list | open | compose | drafts
    opened: null,
    root: null,
  };
  D.M = M;

  const words = { drafts: "Drafts", junk: "Junk", trash: "Trash", inbox: "Inbox", sent: "Sent" };
  // the drafts Mail counts and lists: a text is never one of them; it shows on its card, with one Send (note 39)
  const mailDrafts = () => M.drafts.filter((d) => !D.isText(d));
  D.isText = (d) => d.kind === "text" || d.channel === "text";
  const noCard = () =>!!M.folder && (SPECIAL.includes(M.folder.role) || !!M.folder.apart);
  const cardsOn = () => D.settings.card_button !== false;
  const item = (hd) => ({ mailbox: hd.mailbox, message_id: hd.message_id, date: hd.date });

  // ---------------------------------------------------------------------------------------------------- accounts
  async function loadAccounts() {
    const r = await desk.data("mailboxes", {});
    const list = r && !D.bad(r) && Array.isArray(r.mailboxes) ? r.mailboxes : null;
    if (list && list.length) {
      M.accounts = list.map((a) => ({ mailbox: String(a.mailbox || "").toLowerCase(), name: a.name || a.mailbox, folders: a.folders || [] }));
      M.accountsWhy = "";
    } else {
      M.accounts = null;
      M.accountsWhy = list ? "No mailboxes are linked yet." : "The list of mailboxes is not available (" + D.why(r) + "), so only the standard folders are shown.";
    }
    if (M.accounts && !M.accounts.some((a) => a.mailbox === M.mailbox)) M.mailbox = M.accounts[0].mailbox;
    if (!M.folder) M.folder = { role: "inbox", path: "", label: "Inbox" };
  }

  // In an archive folder or anywhere under one: any part of its path or name (the gate's own rule), or a folder above it whose role is archive.
  function underArchive(f, have) {
    const path = String(f.path || "").toLowerCase();
    return [f.path, f.name].some((x) => String(x || "").split(/[\/\\.]/).some((p) => NEVER.test(p.trim()))) ||
      have.some((a) => a.role === "archive" && a.path && path.startsWith(String(a.path).toLowerCase() + "/"));
  }

  // Every folder the mailbox has (decision 171): the standard five by role, then each other folder by its own name (the last part of its path, as the
  // server names it), under its parent; a name shown twice is told apart. A folder that does not count, or is or lies under an archive folder, is "apart":
  // listed by date through the add-on as Drafts, Junk and Trash are, with no Card button and no move; only the others are move targets (D36).
  function foldersOf(acct) {
    const out = [], have = acct ? acct.folders : [], listed = new Set();
    const own = (f) => String(f.path || "").split(/[\/\\]/).filter(Boolean).pop() || f.name || String(f.path || "");
    for (const [role, label] of STANDARD) {
      const f = have.find((x) => x.role === role);
      if (f) listed.add(f.path);
      out.push({ role, path: f ? f.path : "", label, own: f ? own(f) : label });
    }
    for (const f of have) {
      if (listed.has(f.path)) continue;
      const apart = f.counts === false || f.role === "archive" || underArchive(f, have);
      out.push({ role: "other", path: f.path, label: own(f), depth: String(f.path).split("/").length - 1, apart, move: !apart });
    }
    const same = (x) => out.filter((y) => y.label.toLowerCase() === x.label.toLowerCase()).length > 1;
    out.filter((x) => x.role !== "other" && x.own.toLowerCase() !== x.label.toLowerCase() && same(x)).forEach((x) => { x.label += " (" + x.own + ")"; });
    out.filter((x) => x.path && same(x)).forEach((x) => { x.label += " (" + x.path + ")"; });
    return out;
  }
  D.mailFolders = foldersOf;

  // ------------------------------------------------------------------------------------------------------ layout
  function show(el) {
    M.root = el;
    M.drafts = M.drafts || [];
    M.sideEl = h("nav", { class: "glass side col shut", id: "mailfolders", "aria-label": "Mailboxes and folders", style: "padding:12px;gap:2px" });   // shut: on a phone, hidden until Folders
    M.listEl = h("div", { class: "glass main col", style: "gap:10px" });
    M.viewEl = h("div", { class: "glass main col", style: "gap:16px;padding:20px 24px", hidden: true });
    M.barEl = h("div", { class: "sec-h" });
    M.searchEl = h("input", { type: "search", placeholder: "Search mail" });
    const searchRow = h("form", { class: "row", on: { submit: (e) => { e.preventDefault(); D.search(M.searchEl.value, { mailbox: M.mailbox, channel: "mail" }); } } },
      h("label", { style: "flex:1 1 260px" }, h("span", { class: "vh" }, "Search mail"), M.searchEl),
      h("button", { type: "submit", class: "btn" }, "Search"),
      h("button", { type: "button", class: "btn own", on: { click: () => compose({ kind: "email", mailbox: M.mailbox }) } }, "New email"),
      h("button", { type: "button", class: "btn", on: { click: () => reload() } }, "Refresh"),
      M.foldBtn = h("button", { type: "button", class: "btn phone", "aria-controls": "mailfolders", "aria-expanded": "false", on: { click: () => fold() } }, "Folders"));
    el.append(h("section", { class: "sec" }, M.barEl,
      h("div", { class: "sec-b" }, searchRow, h("div", { class: "panes" }, M.sideEl, h("div", { class: "grow", style: "flex:999 1 560px;min-width:0;display:flex;flex-direction:column;gap:16px" }, M.listEl, M.viewEl)))));
    drawBar();
    M.view = "list";
    start();
  }

  async function start() {
    M.listEl.replaceChildren(D.empty("Opening your mail..."));
    await loadAccounts();
    drawSide();
    loadDrafts();
    await loadList(false);
  }

  function drawBar() {
    const n = mailDrafts().length;
    M.barEl.replaceChildren(h("button", { type: "button", on: { click: () => showFolder({ role: "inbox", path: "", label: "Inbox" }) } }, "Mail"),
      h("span", { class: "small" }, n === 0 ? "No drafts waiting" : n === 1 ? "1 draft is ready to send" : n + " drafts are ready to send"),
      h("button", { type: "button", class: "btn", on: { click: () => showDrafts() } }, "Open Drafts"));
  }

  // on a phone the folder list opens and shuts under Folders; on a wide screen it is always there
  function fold(open) {
    const shut = open === undefined ? !M.sideEl.classList.contains("shut") : !open;
    M.sideEl.classList.toggle("shut", shut);
    M.foldBtn.setAttribute("aria-expanded", String(!shut));
  }

  function drawSide() {
    M.sideEl.replaceChildren();
    if (M.accountsWhy) M.sideEl.append(h("p", { class: "small", style: "padding:6px 10px" }, M.accountsWhy));
    const list = M.accounts || [{ mailbox: null, name: "All mailboxes", folders: [] }];
    for (const a of list) {
      const here = a.mailbox === M.mailbox;
      // the open account's label folds its folders away and leaves the list as it is; a folded one opens, with its Inbox
      M.sideEl.append(h("button", { type: "button", class: "box name", "aria-expanded": String(here && !M.folded), on: { click: () => {
        if (here && !M.folded) { M.folded = true; drawSide(); return; }
        M.folded = false; M.mailbox = a.mailbox; showFolder({ role: "inbox", path: "", label: "Inbox" }); drawSide(); } } }, a.mailbox || a.name));
      if (!here || M.folded) continue;
      for (const f of foldersOf(a.mailbox ? a : null)) {
        const on = M.folder && M.folder.role === f.role && (f.role !== "other" || M.folder.path === f.path);
        const kids = [f.label];
        if (f.role === "drafts" && mailDrafts().length) kids.push(h("span", { class: "push" }, mailDrafts().length));
        M.sideEl.append(h("button", { type: "button", class: "box" + (on ? " on" : ""), style: f.depth ? "padding-left:" + (10 + 18 * f.depth) + "px" : null,
          on: { click: () => { fold(false); return f.role === "drafts" ? showDrafts(f) : showFolder(f); } } }, kids));
      }
    }
  }

  function showView(node, which) {
    M.view = which;
    M.listEl.hidden = which !== "list";
    M.viewEl.hidden = which === "list";
    if (which !== "list") { M.viewEl.replaceChildren(node); D.top(); }
  }
  function back() { M.opened = null; showView(null, "list"); if (!M.listEl.children.length) renderList(); }

  // ---------------------------------------------------------------------------------------------------- the list
  async function fetchPage(f, cursor) {
    if (SPECIAL.includes(f.role) || f.apart) {                         // through the add-on, by date: not in the index
      if (!M.mailbox) return { ok: false, why: "Pick a mailbox first: " + f.label + " is listed one mailbox at a time." };
      const a = { mailbox: M.mailbox, folder: f.apart ? f.path : f.role, cap: D.PAGE + 1 };
      if (cursor) { a.date_to = cursor.date; a.after_key = cursor.key; }        // by date and key: one of the same date is never skipped
      const r = await desk.data("special_folder", a);
      if (D.bad(r)) return r;
      const msgs = Array.isArray(r.messages) ? r.messages : [];
      const rows = msgs.slice(0, D.PAGE).map((m) => ({ mailbox: m.mailbox || M.mailbox, message_id: m.message_id, date: m.date, from: m.from, to: m.to,
        subject: m.subject, read: m.read !== false, flagged: !!m.flagged, sent: f.role === "drafts" }));
      const last = msgs[Math.min(msgs.length, D.PAGE) - 1];
      return { headers: rows, next: (msgs.length > D.PAGE || r.more) && last ? { date: last.date, key: last.key } : null };
    }
    const a = { folder: f.role === "other" ? f.path : f.role, page: { n: D.PAGE } };
    if (M.mailbox) a.mailbox = M.mailbox;
    if (cursor) a.page.before = cursor;
    return desk.data("folder", a);
  }

  async function loadList(more) {
    if (M.loading) return;
    M.loading = true;
    const f = M.folder;
    const r = await fetchPage(f, more ? M.next : null);
    M.loading = false;
    if (M.folder !== f) return;                                          // the folder changed while it was loading
    if (D.bad(r)) { M.listEl.replaceChildren(D.empty(D.why(r))); return; }
    const got = r.headers || [];
    M.headers = more ? M.headers.concat(got) : got;
    M.next = r.next == null ? null : r.next;
    renderList();
  }

  // a live update: the first page again, merged in place; older pages already loaded stay
  async function refreshList() {
    if (M.loading || !M.folder) return;
    const f = M.folder;
    const r = await fetchPage(f, null);
    if (M.folder !== f || D.bad(r)) return;
    const fresh = r.headers || [];
    const key = (x) => x.mailbox + "|" + x.message_id;
    const seen = new Set(fresh.map(key));
    const floor = fresh.length ? fresh[fresh.length - 1].date : null;
    const keep = floor == null ? [] : M.headers.filter((x) => !seen.has(key(x)) && x.date != null && x.date < floor);
    const same = JSON.stringify(fresh.map((x) => [key(x), x.read, x.flagged, x.subject])) ===
      JSON.stringify(M.headers.slice(0, fresh.length).map((x) => [key(x), x.read, x.flagged, x.subject]));
    if (same && keep.length === M.headers.length - fresh.length) return;  // nothing changed: leave the screen alone
    M.headers = fresh.concat(keep);
    if (keep.length === 0 && fresh.length >= D.PAGE) M.next = r.next == null ? null : r.next;
    renderList();
  }

  function reload() { if (M.view === "list") { M.headers = []; M.next = null; M.listEl.replaceChildren(D.empty("Opening...")); loadList(false); } else refreshList(); }

  function showFolder(f) {
    M.folder = f;
    M.headers = []; M.next = null; M.opened = null;
    drawSide();
    showView(null, "list");
    M.listEl.replaceChildren(D.empty("Opening " + f.label + "..."));
    loadList(false);
  }

  function mailRow(hd, opts) {
    opts = opts || {};
    const who = D.parseFrom(hd.sent && hd.to ? hd.to : hd.from);
    const title = (hd.sent && hd.to ? "To " : "") + who.name;
    const open = (e) => { e.preventDefault(); (opts.open || openMessage)(hd); };
    const kids = [];                                 // no Card button on a row: it is on the opened email only (decision 113)
    kids.push(h("a", { href: "#mail", on: { click: open } }, D.avatar(who.name),
      h("span", { class: "grow" }, h("b", {}, title + (hd.read === false ? ", unread" : "")), h("span", { class: "s" }, hd.subject || "(no subject)")),
      h("span", { class: "small" }, D.when(hd.date))));
    return h("div", { class: "mrow" + (hd.read === false ? " new" : "") }, kids);
  }
  D.mailRow = mailRow;

  function renderList() {
    const y = window.scrollY;
    const f = M.folder;
    const unread = M.headers.filter((x) => x.read === false).length;
    const rows = M.headers.map((hd) => mailRow(hd));
    const nodes = [h("h3", {}, f.label + (M.mailbox ? ", " + M.mailbox : ""), unread ? h("span", { class: "small", style: "font-weight:400" }, " " + unread + " unread shown") : null)];
    if (!rows.length) nodes.push(D.empty("Nothing in " + f.label + "."));
    nodes.push(...rows);
    if (M.next != null) nodes.push(h("button", { type: "button", class: "btn", style: "align-self:center", on: { click: (e) => { e.target.disabled = true; loadList(true); } } }, "Older mail"));
    M.listEl.replaceChildren(...nodes);
    if (M.view === "list") window.scrollTo(0, y);
  }

  // ------------------------------------------------------------------------------------------- an opened message
  async function openMessage(hd) {
    M.opened = hd;
    showView(h("p", { class: "empty" }, "Opening..."), "open");
    const [r, pictures] = await Promise.all([desk.data("open_email", item(hd)), desk.data("setting", { name: "load_email_pictures" })]);   // as it is now
    if (M.opened !== hd) return;
    if (D.bad(r) || (r && r.message_id === undefined && r.subject === undefined && r.text === undefined)) {
      showView(h("div", { class: "col" }, backRow(), D.empty("This email could not be opened: " + D.why(r))), "open");
      return;
    }
    if (D.settings.mark_read_when_opened === true && hd.read === false) { hd.read = true; renderList(); }
    showView(openView(hd, r, pictures === true), "open");
  }

  function backRow() {
    return h("div", { class: "row" }, h("button", { type: "button", class: "btn quiet", on: { click: back } },
      h("span", { "aria-hidden": "true" }, "‹ "), "Back to " + (M.folder ? M.folder.label : "the list")));
  }

  function openView(hd, m, pictures) {
    const who = D.parseFrom(m.from || hd.from);
    const status = h("span", { class: "small", role: "status" });
    const act = async (type, extra, say) => {
      const r = await desk.press("act", { action: { type, items: [item(hd)], ...(extra || {}) } });
      if (!r || r.done === false || r.ok === false) { status.textContent = (r && (r.why || r.ask)) || "That did not work."; return; }
      status.textContent = (r.line || say) + " ";
      if (r.undo) status.append(h("button", { type: "button", class: "lnk", on: { click: async () => { const u = await desk.press("undo", { entry: r.undo }); status.textContent = u && u.undone === true ? "Undone." : D.why(u); } } }, "Undo"));
      if (type === "mark_unread") { hd.read = false; renderList(); }
      if (type === "flag" || type === "unflag") { hd.flagged = type === "flag"; m.flagged = hd.flagged; flagBtn.textContent = m.flagged ? "Unflag" : "Flag"; }
    };
    const flagBtn = h("button", { type: "button", class: "btn", on: { click: () => act(m.flagged ? "unflag" : "flag", null, m.flagged ? "Flag taken off." : "Flagged.") } }, m.flagged ? "Unflag" : "Flag");
    const answers = { mailbox: hd.mailbox, message_id: hd.message_id, date: hd.date };
    const reply = (kind) => compose({ kind, mailbox: hd.mailbox, answers });
    const acct = (M.accounts || []).find((a) => a.mailbox === hd.mailbox);
    const targets = acct ? foldersOf(acct).filter((f) => f.move) : [];
    const move = targets.length ? h("label", {}, h("span", { class: "vh" }, "Move to a folder"),
      h("select", { on: { change: (e) => { const p = e.target.value; e.target.selectedIndex = 0; if (p) act("move", { folder: p }, "Moved."); } } },
        h("option", { value: "" }, "Move to a folder"), targets.map((f) => h("option", { value: f.path }, f.label)))) : null;
    const buttons = [];
    if (!noCard() && cardsOn()) buttons.push(D.cardButton("mail:" + hd.mailbox + ":" + hd.message_id, "Opens the card this email is on. With no card yet, I make one.", () => item(hd), "own"));
    buttons.push(h("button", { type: "button", class: "btn", on: { click: () => reply("reply") } }, "Reply"),
      h("button", { type: "button", class: "btn", on: { click: () => reply("reply_all") } }, "Reply all"),
      h("button", { type: "button", class: "btn", on: { click: () => reply("forward") } }, "Forward"));
    if (!noCard()) buttons.push(h("button", { type: "button", class: "btn", on: { click: () => act("mark_unread", null, "Marked unread.") } }, "Mark unread"), flagBtn);
    if (move && !noCard()) buttons.push(move);

    const out = [backRow(), h("h2", { style: "font-size:24px" }, m.subject || hd.subject || "(no subject)"),
      h("div", { class: "bar" }, D.avatar(who.name), h("div", { class: "grow" }, h("b", {}, who.name), " ", h("span", { class: "small" }, who.addr),
        h("br"), h("span", { class: "small" }, "To " + (Array.isArray(m.to) ? m.to.join(", ") : m.to || "") + (m.cc && m.cc.length ? "; Cc " + [].concat(m.cc).join(", ") : ""))),
        h("span", { class: "small" }, D.when(m.date || hd.date, true))),
      h("div", { class: "row" }, buttons), status];
    if (m.encrypted) out.push(h("p", { class: "small" }, "This email is encrypted; only what the assistant could read is shown."));
    out.push(body(m, pictures));
    if (m.remote_pictures && !pictures) out.push(h("p", { class: "small" }, m.remote_pictures + " picture(s) from the web are not loaded."));
    if (m.calendar && m.calendar.text) out.push(h("div", { class: "sunk" }, h("b", {}, "An invitation is in this email"), h("p", { class: "small", style: "white-space:pre-wrap" }, m.calendar.text)));
    for (const a of m.attachments || []) out.push(attachmentRow(hd, a));
    return h("div", { class: "col", style: "gap:16px" }, out);
  }

  // What the email's frame may reach: no outside address at all, whatever is in the email; with "load email pictures" on, pictures over https only.
  const policy = (pictures) => "default-src 'none'; img-src data:" + (pictures === true ? " https:" : "") +
    "; style-src 'unsafe-inline'; script-src 'none'; form-action 'none'";
  D.mailPolicy = policy;

  // the safe layout: the desk already removed scripts, frames and forms; it is shown in a frame that runs nothing
  function body(m, pictures) {
    if (m.html) {
      const doc = '<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="' + policy(pictures) + '">' +
        '<meta http-equiv="x-dns-prefetch-control" content="off">' +
        '<base target="_blank"><style>body{margin:0;font:15px/1.5 system-ui,sans-serif;color:#1b1b22;background:#fff;padding:18px 20px;overflow-wrap:anywhere}img{max-width:100%;height:auto}</style>' + m.html;
      const fr = h("iframe", { class: "mailframe", title: "The email", sandbox: "allow-same-origin allow-popups allow-popups-to-escape-sandbox", referrerpolicy: "no-referrer" });
      fr.srcdoc = doc;
      fr.addEventListener("load", () => {
        try { fr.style.height = Math.min(fr.contentDocument.documentElement.scrollHeight + 4, 4000) + "px"; } catch (e) { fr.style.height = "480px"; }
      });
      return fr;
    }
    return h("div", { class: "mailbody" }, m.text || "(this email has no words)");
  }
  D.mailBody = body;        // the card's email view shows the email this same way (note 30)

  function attachmentRow(hd, a) {
    const status = h("span", { class: "small" });
    const get = async (openIt) => {
      status.textContent = "Getting it...";
      const r = await desk.data("attachment", { ...item(hd), part: a.part });
      if (D.bad(r) || !r.base64) { status.textContent = "Could not get it: " + D.why(r); return; }
      status.textContent = "";
      const bin = atob(r.base64), bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
      const type = OPENABLE.test(r.type || a.type || "") ? (r.type || a.type) : "application/octet-stream";
      const url = URL.createObjectURL(new Blob([bytes], { type }));
      if (openIt && type !== "application/octet-stream") window.open(url, "_blank", "noopener");
      else h("a", { href: url, download: r.name || a.name || "file" }).click();
      setTimeout(() => URL.revokeObjectURL(url), 120000);
    };
    const canOpen = OPENABLE.test(a.type || "");
    return h("div", { class: "sunk row" },
      h("span", { class: "grow" }, h("b", {}, a.name || "attachment"), " ", h("span", { class: "small" }, a.size ? Math.max(1, Math.round(a.size / 1024)) + " KB" : "")),
      status, canOpen ? h("button", { type: "button", class: "btn", on: { click: () => get(true) } }, "Open") : null,
      h("button", { type: "button", class: "btn", on: { click: () => get(false) } }, "Download"));
  }

  // ------------------------------------------------------------------------------------------------------ drafts
  async function loadDrafts() {
    const r = await desk.data("drafts", {});
    if (D.bad(r)) { M.draftsWhy = D.why(r); return; }
    M.draftsWhy = "";
    M.drafts = r.drafts || [];
    if (!M.barEl) return;                        // Mail was not opened yet
    drawBar();
    drawSide();
    if (M.view === "drafts" && M.draftsEl) drawDrafts();
  }

  function stateLine(d) {
    if (d.state === "sending") return "Sending now.";
    if (d.state === "not_known") return "Not known whether it went. Send is off until the assistant sees that it went, or you check.";
    if (d.state === "not_sent") return "Not sent" + (d.why ? ": " + d.why : "") + ". Send is back.";
    if (d.state === "waiting") return "Waiting for your Send. It goes exactly as you see it, once.";
    return d.state || "";
  }

  // one draft, exactly as it would go, with its buttons
  function draftView(d, after) {
    const kv = (k, v) => (v && String(v).length ? h("div", { class: "kv" }, h("span", { class: "lab" }, k), h("span", {}, [].concat(v).join(", "))) : null);
    const status = h("p", { class: "small", role: "status" }, stateLine(d));
    const refresh = async () => { await loadDrafts(); if (after) after(); };
    const buttons = [];
    if (d.send_on) {
      buttons.push(h("button", { type: "button", class: "btn main", title: "Sends exactly what you see here, once.", on: { click: async (e) => {
        const b = e.target; b.disabled = true; b.hidden = true;                 // row 263: gone at its press
        const r = await desk.press("send", { draft: { id: d.id, fingerprint: d.fingerprint } });
        if (!r) return;
        if (r.sent !== true && r.sent !== null) { b.disabled = false; b.hidden = false; }
        status.textContent = r.sent === true ? "Sent." : r.sent === null ? "Handed over, but the ending is not known. Send is off until it is found." : (r.why || "Not sent.");
        await refresh();
      } } }, "Send"));
      if (["email", "reply", "reply_all", "forward"].includes(d.kind)) buttons.push(h("button", { type: "button", class: "btn", on: { click: () => { if (D.section !== "mail") D.go("mail"); compose({ edit: d }); } } }, "Edit"));
      buttons.push(h("button", { type: "button", class: "btn", title: "Throws this draft away. Nothing is sent.", on: { click: async () => {
        const r = await desk.press("draft", { draft: { id: d.id, drop: true } });
        status.textContent = D.bad(r) || r.drafted === false ? (r && r.why) || "Not dropped." : "Dropped.";
        await refresh();
      } } }, "Drop"));
    } else if (d.state === "not_known") {
      buttons.push(h("button", { type: "button", class: "btn", on: { click: async () => {
        const r = await desk.press("checked_not_sent", { draft: d.id });
        status.textContent = r && r.send_again ? "Noted. Send is back." : (r && r.why) || "Not changed.";
        await refresh();
      } } }, "I checked: it was not sent. Let me send again."));
    }
    // each draft kind in its own words (decision 194, under the owner's rule "Fix principles first"); a kind not listed is a plain message, never an email
    const kind = { email: "Email", reply: "Email", reply_all: "Email", forward: "Email", invite_answer: "Email", unsubscribe: "Email", text: "Text", addition: "Message", event: "Invite" }[d.kind] || "Message";
    const ev = d.event && typeof d.event === "object" ? d.event : {}, at = (x) => (x ? new Date(x).toLocaleString("en-US", { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) : "");
    const lines = kind === "Email" ? [kv("From", d.from || d.mailbox), kv("To", d.to), kv("Cc", d.cc), kv("Bcc", d.bcc), kv("Subject", d.subject)]
      : kind === "Text" ? [kv("To", d.conversation || d.to)]
      : kind === "Invite" ? [kv("Event", ev.title), kv("When", [at(ev.start), at(ev.end)].filter(Boolean).join(" to ")), kv("Where", ev.place), kv("Guests", (ev.guests || []).map((g) => (g && typeof g === "object" ? g.email || g.name || "" : String(g))))]
      : [kv("To", d.to)];
    return h("div", { class: "sunk draftbox" },
      h("div", { class: "row" }, h("span", { class: "tag" }, kind), h("span", { class: "tag q" }, d.state === "waiting" ? "Waiting" : d.state === "not_known" ? "Not known" : d.state === "not_sent" ? "Not sent" : d.state)),
      ...lines,
      h("div", { class: "words" }, d.body || ""),
      (d.files || []).length ? h("div", { class: "small" }, "Files: " + d.files.map((f) => f.name).join(", ")) : null,
      status, h("div", { class: "row" }, buttons));
  }
  D.draftView = draftView;
  D.loadDrafts = loadDrafts;

  function showDrafts() {
    M.draftsEl = h("div", { class: "col", style: "gap:12px" });
    showView(h("div", { class: "col", style: "gap:16px" }, backRow(), h("h2", {}, "Drafts"), M.draftsEl,
      h("h3", {}, "Saved in " + (M.mailbox || "your mailboxes") + ", Drafts folder"), h("div", { class: "col", id: "folder-drafts" })), "drafts");
    drawDrafts();
    const holder = M.viewEl.querySelector("#folder-drafts");
    const f = { role: "drafts", path: "", label: "Drafts" };
    M.folder = f;
    drawSide();
    fetchPage(f, null).then((r) => {
      if (M.view !== "drafts" || !holder.isConnected) return;
      if (D.bad(r)) { holder.replaceChildren(D.empty(D.why(r))); return; }
      M.headers = r.headers || [];
      M.next = r.next == null ? null : r.next;
      renderList();
      holder.replaceChildren(...(M.headers.length ? M.headers.map((hd) => mailRow(hd)) : [D.empty("No saved drafts.")]));
    });
  }
  function drawDrafts() {
    if (!M.draftsEl) return;
    M.draftsEl.replaceChildren(...(mailDrafts().length ? mailDrafts().map((d) => draftView(d)) : [D.empty(M.draftsWhy || "No drafts are waiting to be sent.")]));
  }

  // ----------------------------------------------------------------------------------------------------- compose
  function addrs(s) { return String(s || "").split(/[;,]/).map((x) => x.trim()).filter(Boolean); }
  function toBase64(file) {
    return new Promise((res, rej) => { const r = new FileReader(); r.onload = () => res(String(r.result).split(",")[1] || ""); r.onerror = rej; r.readAsDataURL(file); });
  }

  // init: {kind, mailbox, answers} for a new email, reply, reply all or forward; or {edit: draft} to change a waiting draft
  function compose(init) {
    const e = init.edit || null;
    const kind = e ? e.kind : init.kind || "email";
    const files = e ? (e.files || []).map((f) => ({ ...f, kept: true })) : [];
    const accounts = (M.accounts || []).map((a) => a.mailbox);
    const from = h("select", {}, accounts.length ? accounts.map((a) => h("option", { value: a, selected: a === (e ? e.mailbox : init.mailbox) }, a)) : h("option", { value: "" }, "your first mailbox"));
    const to = h("input", { type: "text", placeholder: "Name or email address", value: e ? [].concat(e.to || []).join(", ") : init.to || "" });
    const cc = h("input", { type: "text", placeholder: "Name or email address", value: e ? [].concat(e.cc || []).join(", ") : "" });
    const bcc = h("input", { type: "text", placeholder: "Name or email address", value: e ? [].concat(e.bcc || []).join(", ") : "" });
    const subject = h("input", { type: "text", placeholder: "Subject", value: e ? e.subject || "" : "" });
    const text = h("textarea", { rows: 10, placeholder: "Write your email" });
    text.value = e ? e.body || "" : "";
    const status = h("p", { class: "small", role: "status" });
    const fileList = h("div", { class: "col", style: "gap:8px" });
    const paint = () => fileList.replaceChildren(...files.map((f, i) => h("div", { class: "sunk row" }, h("span", { class: "grow" }, h("b", {}, f.name || "file")),
      h("button", { type: "button", class: "btn", on: { click: () => { files.splice(i, 1); paint(); } } }, "Remove"))));
    paint();
    const picker = h("input", { type: "file", multiple: true, hidden: true, on: { change: async () => {
      for (const f of picker.files) files.push({ name: f.name, type: f.type || "application/octet-stream", base64: await toBase64(f) });
      picker.value = ""; paint();
    } } });
    const go = h("button", { type: "button", class: "btn main", title: "Shows exactly what would go, with a Send button.", on: { click: async () => {
      go.disabled = true; go.hidden = true; status.textContent = "Making the draft...";
      const draft = { kind, mailbox: from.value || undefined, to: addrs(to.value), cc: addrs(cc.value), bcc: addrs(bcc.value), subject: subject.value, body: text.value, files: files.map(({ name, type, base64 }) => ({ name, type, base64 })) };
      if (e) draft.id = e.id; else if (init.answers) draft.answers = init.answers;
      const r = await desk.press("draft", { draft });
      go.disabled = false; go.hidden = false;
      if (!r || D.bad(r) || r.drafted === false || r.drafted === undefined) { D.noDraft(status, r); return; }
      await loadDrafts();
      const d = M.drafts.find((x) => String(x.id) === String(r.drafted));
      if (!d) { status.textContent = "The draft was made, but the assistant did not list it. Open Drafts to see it."; return; }
      showView(h("div", { class: "col", style: "gap:16px" }, backRow(), h("h2", {}, "Check it, then press Send"), draftView(d, () => { showView(null, "list"); })), "open");
    } } }, "Show what will go");
    const reply = kind !== "email" && !e;
    const title = e ? "Change the draft" : { email: "New email", reply: "Reply", reply_all: "Reply all", forward: "Forward" }[kind] || "New email";
    showView(h("section", { class: "open col", "aria-label": title, style: "background:none;padding:0" },
      h("div", { class: "bar" }, h("h2", { class: "big" }, title), h("button", { type: "button", class: "btn quiet", title: "Closes this. Nothing is sent.", on: { click: back } }, "Close")),
      h("div", { class: "form", style: "grid-template-columns:minmax(0,1fr)" },
        h("label", {}, "From", from),
        h("label", {}, "To", to),
        h("div", { class: "form" }, h("label", {}, "Cc", cc), h("label", {}, "Bcc", bcc)),
        h("label", {}, "Subject", subject),
        h("label", {}, "Words", text)),
      reply ? h("p", { class: "small" }, "To, the subject and the quoted email are filled in from the email you are answering. Leave them empty to use them.") : null,
      fileList, picker,
      h("div", { class: "row" }, go, h("button", { type: "button", class: "btn", on: { click: () => picker.click() } }, "Attach a file")),
      status), "compose");
  }

  // ---------------------------------------------------------------------------------------------------- section
  D.sections.mail = {
    show,
    changed(changes) {
      if (M.view === "drafts" || changes.some((c) => c.draft !== undefined || c.again)) loadDrafts();
      if (M.view === "list") refreshList();
    },
  };
  D.openDrafts = () => { D.go("mail"); setTimeout(() => showDrafts(), 0); };
  D.openMail = (hd) => { D.go("mail"); setTimeout(() => openMessage(hd), 0); };
  D.mailCompose = compose;
})();
