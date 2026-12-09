// assistant-ops.js: the desk's operations, one dispatcher, reached over the desk link and, read-only, over the door. Loaded after helpers.js and uses
// its functions (T, errText, sleep, walkParts, headerVal, stripId, authorAddr, ctxOf, folderRule, roleOfFolder, runQuery,
// mailAccounts, htmlText, partText, calFromRaw). Does nothing unless link/config.json is in the add-on (the desk writes it when it makes the add-on file).
// The link is link.js's linkRun made permanent: two standing requests (page lane, background lane), at most 3 page and 2 background requests per mailbox
// at once, a page request never waits behind a background one, the token on every request, a cancel on the page lane (P21).
// Build guard (config build_guard, on while building): sends, mail changes, calendar writes and contact writes act only on made-up Desk test items between
// his own addresses, read from Thunderbird's accounts; never a delete for good.
(() => {
  const CAP = { page: 3, bg: 2 };          // requests running at once, per mailbox and lane
  const UPLOADS = { page: 2, bg: 2 };      // answers posted at once per lane; with the two standing polls that is the 6 connections allowed to one host
  const BIG = 2 * 1024 * 1024, WORDS_MAX = 100000, HTML_MAX = 1500000, ATT_MAX = 25 * 1024 * 1024, DOOR_AT_ONCE = 2;
  const ANSWER_MAX = 36 * 1024 * 1024;     // the desk's server takes no larger answer (assistant\web.py MAX_FILES)
  const PART = 8000000;                    // letters of messages in one answer of fetch_new or fetch_range; the rest comes in a next part
  const UNNAMED = "unnamed file", UNDATED_AGAIN = 600000;
  // After a move: when a folder is asked to refresh, and how long it is waited for. Seen live 12/2, 4 of 4: the target's first ask, right after the request,
  // gives no end signal, a later one does.
  const ASK_AT = [0, 2000, 4000, 6000, 8000, 10000, 15000, 30000], SOURCE_MS = 2000, SILENT_MS = 60000;
  const VERSION = browser.runtime.getManifest().version;

  // ---------- pure parts (also run offline) ----------
  function safeErr(e) { return errText(e).replace(/<[^>]*>/g, "<..>").replace(/\b[\w.+-]+:\/\/\S+/g, "(uri)").replace(/[^\s@<>"']+@[^\s@<>"']+/g, "(address)"); }
  function tidy(s) {
    return String(s || "").replace(/[­​-‏⁠﻿]/g, "").replace(/\bhttps?:\/\/([^\s/<>"')\]]+)[^\s<>"')\]]*/gi, " $1 ")
      .replace(/[^\s]{61,}/g, " ").replace(/[-_=*~.]{4,}/g, " ").replace(/\s+/g, " ").trim().slice(0, WORDS_MAX).replace(/[\ud800-\udbff]$/, "");
  }
  // At most n letters, never ending in half a character.
  function cut(s, n) { return s.length > n ? s.slice(0, n).replace(/[\ud800-\udbff]$/, "") : s; }
  // What leaves the add-on as JSON: half a character that an email itself holds becomes the replacement sign, so the desk can store it.
  function toJson(o) { return JSON.stringify(o, (k, v) => (typeof v === "string" && v.isWellFormed && !v.isWellFormed() ? v.toWellFormed() : v)); }
  function spaced(h) { return cut(String(h || ""), HTML_MAX).replace(/<(?=\/?(?:td|th|tr|p|div|br|li|h[1-6]|table|blockquote|hr|option|dt|dd)\b)/gi, " <"); }
  // door.js partsOf, plus the part types in order (for an invite that came only as html), and the files that came without a name
  function partsOf(full) {
    const o = { plain: "", html: "", attachments: [], encrypted: false, types: [] };
    // a file without a name: a part that is no text of the email, no container and no signature, or a text sent as an attachment
    const nameless = (p, t) => p.partName && t && !/^multipart\/|signature/.test(t) && (!t.startsWith("text/") || /^\s*attachment/i.test(headerVal(p.headers || {}, "content-disposition")));
    walkParts(full, (p) => {
      const t = String(p.contentType || "").toLowerCase(); if (/multipart\/encrypted|pkcs7-mime/.test(t)) o.encrypted = true;
      if (!/^multipart\//.test(t)) o.types.push(t.split(";")[0]);
      if (p.name || nameless(p, t)) o.attachments.push({ part: p.partName, name: p.name || UNNAMED, type: t.split(";")[0], size: p.size || 0 });
      else if (p.body && t.startsWith("text/html")) o.html += p.body; else if (p.body && t.startsWith("text/plain")) o.plain += p.body + "\n";
    });
    if (o.encrypted) o.attachments = [];      // reading one could ask for a pass phrase
    return o;
  }
  function wordsOf(b) { return tidy(b.plain.trim().length > 20 || !b.html ? b.plain : htmlText(spaced(b.html))); }
  // Thunderbird's date of a message in ms; NaN when the email had none that could be read (nothing, or a date on or before 1 January 1970)
  function goodDate(m) { const t = new Date(m.date).getTime(); return t >= DAY ? t : NaN; }
  // When the last server took it in: the time at the end of the top Received line; NaN when there is none
  function receivedOf(hd) {
    const r = hd && hd.received, s = String((Array.isArray(r) ? r[0] : r) || "");
    const t = s.includes(";") ? Date.parse(s.slice(s.lastIndexOf(";") + 1).replace(/\([^)]*\)/g, " ").replace(/\s+/g, " ").trim()) : NaN;
    return t >= DAY && t < Date.now() + DAY ? t : NaN;
  }
  // link.js makeQueues and makeGate, unchanged
  function makeQueues(cap, run) {
    const q = {}, active = {}, st = { pageActive: 0, maxActive: 0, now: 0 };
    const pump = (k, lane) => {
      while ((active[k] || 0) < cap[lane] && q[k] && q[k].length) {
        const job = q[k].shift();
        active[k] = (active[k] || 0) + 1; st.now++; if (lane === "page" && job.a) st.pageActive++;
        st.maxActive = Math.max(st.maxActive, st.now);
        Promise.resolve().then(() => run(job)).catch(() => {}).then(() => { active[k]--; st.now--; if (lane === "page" && job.a) st.pageActive--; pump(k, lane); });
      }
    };
    return { st, add(job) { const lane = job.lane === "bg" ? "bg" : "page", k = lane + "|" + (job.a || "-"); (q[k] = q[k] || []).push(job); pump(k, lane); } };
  }
  function makeGate(n) {
    let free = n; const wait = [];
    return async (fn) => {
      if (free > 0) free--; else await new Promise((r) => wait.push(r));
      try { return await fn(); } finally { if (wait.length) wait.shift()(); else free++; }
    };
  }
  // audit2 snap/diffSnap, per message. rows: { key, date, folders: [paths], read, flagged }. snap: key -> [folders joined, read, flagged, date]
  function snapOf(groups) { const s = {}; for (const g of groups) s[g.key] = [g.folders.map((f) => f.path).sort().join("\n"), g.read ? 1 : 0, g.flagged ? 1 : 0, g.date]; return s; }
  function changesOf(old, now, fromMs) {
    const out = [];
    for (const [k, o] of Object.entries(old || {})) {
      if (!(o[3] >= fromMs)) continue;                       // outside this look's dates: not compared
      const n = now[k];
      if (!n) { out.push({ key: k, gone: true }); continue; }
      const c = { key: k };
      if (n[0] !== o[0]) c.folders = n[0] ? n[0].split("\n") : [];
      if (n[1] !== o[1]) c.read = !!n[1];
      if (n[2] !== o[2]) c.flagged = !!n[2];
      if (Object.keys(c).length > 1) out.push(c);
    }
    return out;
  }
  const DESK_SUBJECT = /^(?:(?:[Rr][Ee]|[Ff][Ww][Dd]?|Accepted|Tentative|Declined): ?)*(?:Desk|Assistant) test( |:|$)/;
  const DESK_CONTACT = /^(?:Desk|Assistant) test/;
  // vCard facts (audit2 cardFacts)
  const unfoldV = (v) => String(v || "").replace(/\r?\n[ \t]/g, "");
  const digits = (s) => String(s || "").replace(/\D/g, "");
  function cardFacts(v) {
    const l = unfoldV(v).split(/\r?\n/), val = (n) => l.filter((x) => new RegExp("^(?:[\\w-]+\\.)?" + n + "[;:]", "i").test(x)).map((x) => x.slice(x.lastIndexOf(":") + 1).trim());
    return { name: val("FN")[0] || "", emails: val("EMAIL").map((x) => x.toLowerCase()), tels: val("TEL").map(digits).filter(Boolean) };
  }
  // A card's lines, without what the address book itself writes, in one order: is it still the same card? The same rule as gate.py _card_lines.
  function cardLines(v) {
    const s = new Set();
    for (const x of unfoldV(v).split(/\r?\n/)) {
      const m = /^(?:[\w-]+\.)?([\w-]+)((?:;(?:"[^"]*"|[^":])*)?):([\s\S]*)$/.exec(x); if (!m || /^(BEGIN|END|VERSION|PRODID|REV|UID)$/i.test(m[1])) continue;
      s.add(JSON.stringify([m[1].toUpperCase(), m[2].toUpperCase().replace(/"/g, "").split(";").sort().join(";"), m[3].trim()]));
    }
    return [...s].sort().join("\n");
  }
  // ---------- end of pure parts ----------

  let CFG = null;
  const REFRESHED = new Map();      // accountId|path -> when Thunderbird's last finished refresh of that folder started
  async function loadCfg() { try { const r = await fetch(messenger.runtime.getURL("link/config.json"), { cache: "no-store" }); return r.ok ? await r.json() : null; } catch (e) { return null; } }
  // The keys are kept in Thunderbird: a file that brings keys renews them; a file without (the public copy, updated by Thunderbird) goes on with the kept ones.
  async function loadKeys() {
    const file = await loadCfg(), local = typeof browser !== "undefined" && browser.storage && browser.storage.local;
    if (!file || !local) return file;
    try {
      if (file.link_token) { await local.set({ keys: { link_token: file.link_token, door_token: file.door_token || "" } }); return file; }
      const kept = (await local.get("keys")).keys;
      return kept && kept.link_token ? Object.assign({}, file, { link_token: kept.link_token, door_token: kept.door_token }) : file;
    } catch (e) { return file; }
  }
  const guardOn = () => !CFG || CFG.build_guard !== false;
  async function ownAddrs() { const s = new Set(); for (const a of await T(messenger.accounts.list(false))) for (const i of a.identities || []) if (i.email) s.add(String(i.email).toLowerCase()); return s; }

  // ---------- mailboxes ----------
  // A mailbox is a Thunderbird account, named by its first identity's address.
  let BOXES = new Map(), boxesAt = 0;
  async function loadBoxes(fresh) {
    if (!fresh && BOXES.size && Date.now() - boxesAt < 600000) return BOXES;
    const m = new Map();
    for (const x of await mailAccounts()) {
      const ids = (x.a.identities || []).map((i) => String(i.email || "").toLowerCase()).filter(Boolean); if (!ids.length) continue;
      const ctx = await ctxOf(x.a, x.label), rule = folderRule(ctx.folders, ctx.gmailLike);
      m.set(ids[0], { email: ids[0], identities: ids, name: String(((x.a.identities || [])[0] || {}).name || ""), account: x.a, ctx, rule, kept: new Set(rule.kept.map((f) => f.id)),
        kind: ctx.gmailLike ? "google" : rule.microsoft ? "microsoft" : "other" });
    }
    BOXES = m; boxesAt = Date.now(); return m;
  }
  // decision 195: the mailboxes the folder rule says are Microsoft, for the folder step to use when it cannot read a mailbox's host
  const byFolders = (m) => [...m.values()].filter((b) => b.kind === "microsoft").map((b) => String(b.account.id));
  async function box(email) { let b = (await loadBoxes(false)).get(String(email || "").toLowerCase()); if (!b) b = (await loadBoxes(true)).get(String(email || "").toLowerCase()); if (!b) throw new Error("no such mailbox"); return b; }
  function folderBy(b, want) {
    if (!want) return null;
    if (b.ctx.roles[want] && b.ctx.roles[want].f) return b.ctx.roles[want].f;
    const f = b.ctx.folders.find((x) => String(x.path) === String(want)); if (!f) throw new Error("no such folder");
    return f;
  }
  const keyOf = (m) => stripId(m.headerMessageId || "") || "id" + m.id;
  // An email whose date cannot be read is never dropped: it counts by when it was received, and by the first time it was seen here when that is not known
  // either. dated() finds that out for the ones that need it; whenOf() is then the date of any message.
  const RECEIVED = new Map();
  const whenOf = (b, m) => goodDate(m) || RECEIVED.get(b.email + "|" + keyOf(m)) || NaN;
  async function dated(b, msgs) {
    for (const m of msgs) {
      const k = b.email + "|" + keyOf(m); if (goodDate(m) || RECEIVED.has(k)) continue;
      let t = NaN;
      try { t = receivedOf(messenger.messages.getHeaders ? await T(messenger.messages.getHeaders(m.id), 15000) : (await T(messenger.messages.getFull(m.id, { decrypt: false }), 15000)).headers); } catch (e) { /* the time it was first seen */ }
      RECEIVED.set(k, t || Date.now());
    }
    return msgs;
  }
  // One entry per Message-ID, with every folder it is in (Gmail lists a message under each label).
  function group(b, msgs, own) {
    const by = new Map();
    for (const m of msgs) {
      const k = keyOf(m), f = { path: String((m.folder && m.folder.path) || ""), role: roleOfFolder(m.folder, b.ctx.idRole) };
      let g = by.get(k);
      if (!g) {
        g = { key: k, message_id: stripId(m.headerMessageId || ""), date: whenOf(b, m), subject: m.subject || "", from: m.author || "", to: m.recipients || [], cc: m.ccList || [], bcc: m.bccList || [],
          size: m.size || 0, read: !!m.read, flagged: !!m.flagged, sent: own.has(authorAddr(m.author)), folders: [], ids: [] };
        by.set(k, g);
      } else { g.read = g.read && !!m.read; g.flagged = g.flagged || !!m.flagged; }
      g.folders.push(f); g.ids.push(m.id);
    }
    return [...by.values()];
  }
  // reply lines and unsubscribe lines (audit2 junkcount's way of reading headers)
  async function lines(id) {
    const hd = messenger.messages.getHeaders ? await T(messenger.messages.getHeaders(id), 15000) : (await T(messenger.messages.getFull(id, { decrypt: false }), 15000)).headers || {};
    return { in_reply_to: headerVal(hd, "in-reply-to").trim(), references: headerVal(hd, "references").trim(), list_unsubscribe: headerVal(hd, "list-unsubscribe").trim(), list_unsubscribe_post: headerVal(hd, "list-unsubscribe-post").trim() };
  }
  function linesOfFull(full) { const hd = full.headers || {}; return { in_reply_to: headerVal(hd, "in-reply-to").trim(), references: headerVal(hd, "references").trim(), list_unsubscribe: headerVal(hd, "list-unsubscribe").trim(), list_unsubscribe_post: headerVal(hd, "list-unsubscribe-post").trim() }; }
  // Finds a message by mailbox, Message-ID and date, so a moved one is still found (background.js whereIs, plus a search without dates).
  async function findMsg(b, mid, date) {
    const q = { accountId: b.account.id, headerMessageId: stripId(mid) };
    let l = [];
    if (date) { const d = Number(date); l = (await runQuery(Object.assign({ fromDate: new Date(d - 3600000), toDate: new Date(d + 3600000) }, q), { cap: 50, maxMs: 20000 })).msgs; }
    if (!l.length) l = (await runQuery(q, { cap: 50, maxMs: 30000 })).msgs;
    if (!l.length) { const ids = Object.values(b.ctx.roles).map((r) => r.f).filter(Boolean).map((f) => f.id); const q2 = Object.assign({}, q); delete q2.accountId; q2.folderId = ids; try { l = (await runQuery(q2, { cap: 50, maxMs: 20000 })).msgs; } catch (e) { /* none */ } }
    return l;
  }
  // the copy to open: a counted folder first, the Inbox before others
  function bestCopy(b, l) { return l.slice().sort((x, y) => (b.kept.has(y.folder && y.folder.id) - b.kept.has(x.folder && x.folder.id)) || ((roleOfFolder(y.folder, b.ctx.idRole) === "inbox") - (roleOfFolder(x.folder, b.ctx.idRole) === "inbox")))[0]; }
  // Safe layout: no scripts, frames, forms or handlers; pictures from the web held back unless asked for. What is let through is named, not what is kept
  // out: a link may go to the web, mail or phone; any other address must be a picture inside the email itself. The page's frame has a strict policy besides.
  function safeHtml(h, pictures) {
    const d = new DOMParser().parseFromString(String(h || "").slice(0, HTML_MAX).replace(/[\ud800-\udbff]$/, ""), "text/html"); let remote = 0;
    for (const x of d.querySelectorAll("script,iframe,frame,frameset,object,embed,applet,form,input,button,textarea,select,meta,link,base,noscript,template,svg,math,noembed,noframes")) x.remove();
    const plain = (v) => v.replace(/[\u0000- ]/g, "").replace(/\\/g, "/");       // as a browser reads an address
    // Style text with its escapes undone, so that no name can hide, and without any function or rule that fetches.
    const quiet = (s) => s.replace(/\\([0-9a-f]{1,6})[ \t\r\n\f]?/gi, (x, c) => { const n = parseInt(c, 16); return n && n < 0x110000 && (n < 0xd800 || n > 0xdfff) ? String.fromCodePoint(n) : ""; })
      .replace(/<!--|-->/g, " ").replace(/[\\<]/g, "").replace(/\/\*[\s\S]*?(\*\/|$)/g, " ").replace(/@import/gi, "@x")
      .replace(/(url(?!\s*\(\s*["']?data:image\/)|image-set|image|cross-fade|src|expression)\s*\(/gi, "none(");
    const style = (v, put) => { const q = quiet(v); if (q === v) return; if (/none\(|@x/.test(q)) remote++; if (!pictures) put(q); };
    for (const el of d.querySelectorAll("*")) {
      for (const at of [...el.attributes]) {
        const n = at.name.toLowerCase(), p = plain(at.value), web = n.includes("srcset") ? p.includes("//") : /^(https?:)?\/\//i.test(p), off = () => el.removeAttribute(at.name);
        if (n.startsWith("on") || ["srcdoc", "formaction", "action", "ping", "cite", "longdesc", "data", "codebase", "manifest"].includes(n)) off();
        else if (n === "style") style(at.value, (q) => el.setAttribute("style", q));
        else if (n === "href" && (el.tagName === "A" || el.tagName === "AREA")) { if (!/^(https?:|mailto:|tel:|#)/i.test(p)) off(); }
        else if (["href", "src", "srcset", "background", "poster", "xlink:href", "dynsrc", "lowsrc"].includes(n) || (web && !["alt", "title", "summary"].includes(n))) {
          if (!n.includes("srcset") && /^(data:image\/|cid:)/i.test(p)) continue;
          if (web) remote++;
          if (!pictures || !web || /(java|vb)script:/i.test(p)) off();
        }
      }
      if (el.tagName === "A") { el.setAttribute("target", "_blank"); el.setAttribute("rel", "noopener noreferrer"); }
    }
    for (const s of d.querySelectorAll("style")) style(s.textContent, (q) => { s.textContent = q; });
    return { html: d.body ? d.body.innerHTML : "", remote_pictures: remote };
  }
  async function calendarPart(id) {
    let p = null;
    try { p = await partText(id, "text/calendar", ".ics"); } catch (e) { /* the raw way follows */ }
    if (p && p.text && /BEGIN:VCALENDAR/.test(p.text)) return p;
    try { p = await calFromRaw(id); } catch (e) { p = null; }
    return p && p.text ? p : null;
  }
  // Build guard on a message: made-up Desk test mail between his own addresses
  function deskMsgOk(m, own) {
    const all = [].concat(m.recipients || [], m.ccList || [], m.bccList || []).map(authorAddr);
    return DESK_SUBJECT.test(String(m.subject || "")) && own.has(authorAddr(m.author)) && all.length > 0 && all.every((a) => own.has(a));
  }

  // ---------- the operations ----------
  function makeOps(ctl) {
    const { stop, queues } = ctl;
    // decision 171: a date as the door gives it, ms (a number or all digits) or a day like 2026-12-01; Number alone made a day NaN
    const msOf = (x) => (typeof x === "number" || /^\s*\d+\s*$/.test(String(x)) ? Number(x) : new Date(x).getTime());
    const wantNum = (x, dflt) => (Number.isFinite(Number(x)) && x !== null && x !== "" ? Number(x) : dflt);
    async function pagesQ(q, job, cap, maxQ) {
      const s = Date.now(), msgs = []; let cut = false;
      let res = await T(messenger.messages.query(Object.assign({ messagesPerPage: 500, autoPaginationTimeout: 0 }, q)), maxQ);
      const dropL = async () => { try { await messenger.messages.abortList(res.id); } catch (e) { /* already ended */ } };
      for (;;) {
        for (const m of res.messages) msgs.push(m);
        if (!res.id) break;
        if (job && ctl.isCancelled(job)) { await dropL(); stop(job); }
        if (msgs.length >= cap || Date.now() - s > maxQ) { cut = true; await dropL(); break; }
        res = await T(messenger.messages.continueList(res.id), maxQ);
      }
      return { msgs, cut };
    }
    // decision 171: one folder listed by date gives its newest mail first, whatever order Thunderbird lists it in: each try reads a span back from
    // the top date whole (a week, a month, a year, ten years, then all), and the first span that holds cap messages or more is sorted and cut
    async function newestOf(q, cap, job, shownAt) {      // shownAt: the top date, some of whose mail was shown already: only older mail counts
      const top = q.toDate ? q.toDate.getTime() : Date.now() + DAY;
      for (const days of [7, 31, 366, 3660, 0]) {
        const c = await pagesQ(days ? Object.assign({}, q, { fromDate: new Date(top - days * DAY) }) : q, job, 1000000, 60000);
        const n = shownAt == null ? c.msgs.length : c.msgs.filter((m) => new Date(m.date).getTime() < shownAt).length;
        if (c.cut || n >= cap || !days) return c;
      }
    }
    // Messages Thunderbird keeps with no date at all (1970): a list by dates leaves them out, so they are asked for on their own and added. For the
    // index's many weeks one list is used for 10 minutes.
    const UNDATED = new Map();
    const withUndated = async (b, msgs, job, again) => {
      let u = UNDATED.get(b.account.id);
      if (!u || again || Date.now() - u.at > UNDATED_AGAIN) {
        const c = await pagesQ({ accountId: b.account.id, toDate: new Date(DAY) }, job, 20000, 120000);
        if (c.cut) throw new Error("list not complete in 120 s");
        u = { at: Date.now(), msgs: c.msgs.filter((m) => !goodDate(m)) }; UNDATED.set(b.account.id, u);
      }
      const have = new Set(msgs.map((m) => m.id)), all = msgs.concat(u.msgs.filter((m) => !have.has(m.id))).filter((m) => m.folder && b.kept.has(m.folder.id));
      return dated(b, all);
    };
    const giveWay = async (job) => { const w = Date.now(); while (queues().st.pageActive > 0 && Date.now() - w < 2000) await sleep(20); stop(job); };
    const bigGate = makeGate(1);
    const out = (g) => { const o = Object.assign({}, g); delete o.ids; return o; };
    const letters = (g) => toJson(out(g)).length;

    // The refresh of one folder, by Thunderbird (deskcal.refreshMail, one folder at a time so each one's end is known): finished, no_answer or failed.
    async function refreshOne(b, p) {
      const st = Date.now();
      try {
        const r = await T(messenger.deskcal.refreshMail(b.account.id, [p], 60000), 70000);
        if (r.finished === 1 || r.not_imap || r.not_selectable) { const k = b.account.id + "|" + p; REFRESHED.set(k, Math.max(st, REFRESHED.get(k) || 0)); return "finished"; }
        return r.no_answer ? "no_answer" : "failed";
      } catch (e) { return "failed"; }
    }
    async function refreshFolders(b, paths, job) {
      const res = { folders: paths.length, finished: 0, failed: 0, no_answer: 0 }, queue = paths.slice(), t0 = Date.now();
      const worker = async () => { while (queue.length) { if (job) stop(job); res[await refreshOne(b, queue.shift())]++; } };
      await Promise.all([worker(), worker(), worker()]);
      res.ms = Date.now() - t0; return res;
    }
    // Lists the given folders from a date on: Message-ID -> [messages]
    async function look(b, folderIds, fromMs, toMs) {
      const where = new Map();
      for (const fid of folderIds) {
        const q = { folderId: fid, fromDate: new Date(fromMs) }; if (toMs) q.toDate = new Date(toMs);
        const c = await pagesQ(q, null, 100000, 120000);
        for (const m of c.msgs) { const k = keyOf(m); if (!where.has(k)) where.set(k, []); where.get(k).push(m); }
      }
      return where;
    }

    const OPS = {
      async ping() { return 1; },
      async version() { return { version: VERSION, build_guard: guardOn() }; },
      async accounts() {
        const m = await loadBoxes(true);
        // decision 171: each IMAP mailbox's folder setting, Microsoft ones (by host name) switched to show every folder and read back.
        // all_folders: true / false (only subscribed ones) / null (not IMAP, or not known); folders_why when it could not be done
        let lines = [], folderStep = "";
        try { const r = await T(messenger.deskfolders.showAll(byFolders(m)), 30000); lines = Array.isArray(r) ? r : []; if (!Array.isArray(r)) folderStep = "it gave no answer"; }
        catch (e) { lines = []; folderStep = safeErr(e); }
        const lineOf = (b) => lines.find((l) => l.account === String(b.account.id)) || null;
        return { mailboxes: [...m.values()].map((b) => ({ mailbox: b.email, account_id: b.account.id, name: b.name, kind: b.kind, identities: b.identities,
          microsoft: !!(lineOf(b) && lineOf(b).microsoft), all_folders: lineOf(b) && lineOf(b).now !== null ? !lineOf(b).now : null,
          folders_why: (lineOf(b) && lineOf(b).why) || "",
          folders: b.ctx.folders.filter((f) => !f.isVirtual && !f.isUnified && !f.isTag).map((f) => ({ path: String(f.path), name: String(f.name || ""), role: roleOfFolder(f, b.ctx.idRole), counts: b.kept.has(f.id) })) })), folder_step: folderStep ? { ok: false, why: folderStep } : { ok: true } };
      },
      // New since the saved point, in the folders that count; and changes against the snapshot of the last look (P19). The point's date moves only to
      // where every counted folder's refresh had finished (P27).
      async fetch_new(job) {
        const b = await box(job.a), a = job.args || {}, point = a.point || {}, now = Date.now(), days = wantNum(a.days, 2), own = await ownAddrs();
        const since0 = Number.isFinite(point.since) ? point.since : now - days * DAY, from = Math.min(since0, now - days * DAY);
        const c = await pagesQ({ accountId: b.account.id, fromDate: new Date(from) }, job, 200000, 120000);
        if (c.cut) throw new Error("list not complete in 120 s");
        const groups = group(b, (await withUndated(b, c.msgs, job, true)).filter((m) => goodDate(m) || whenOf(b, m) >= from), own), snap = snapOf(groups);
        const old = point.snap && typeof point.snap === "object" ? point.snap : null;
        const start = wantNum(a.start, 0), fresh = groups.filter((g) => (!old || !(g.key in old)) && g.date >= start);
        const changes = old ? changesOf(old, snap, from) : [];
        // each new message with its words and lines, so the index needs no second read of it (a look brings tens, not thousands)
        const readOne = async (g) => { const full = await T(messenger.messages.getFull(g.ids[0], { decrypt: false }), 60000); g.words = wordsOf(partsOf(full)); Object.assign(g, linesOfFull(full)); };
        let size = 0;
        const queue = fresh.slice(), worker = async () => {
          while (queue.length && size < PART) {
            stop(job); const g = queue.shift();
            try { if (g.size > BIG) await bigGate(() => readOne(g)); else await readOne(g); }
            catch (e) { g.words_error = safeErr(e); try { Object.assign(g, await lines(g.ids[0])); } catch (e2) { g.lines_error = safeErr(e2); } }
            size += letters(g);
          }
        };
        await Promise.all([worker(), worker(), worker()]);
        // what did not fit is left out of the snapshot, so it is new again in the next part (the desk asks for it with this point); the date stays
        const rest = new Set(queue), more = rest.size > 0; for (const g of rest) delete snap[g.key];
        let since = since0, waiting = 0;
        const times = b.rule.kept.map((f) => { const t = REFRESHED.get(b.account.id + "|" + String(f.path)); if (!t) waiting++; return t || 0; });
        if (!waiting && times.length && !more) since = Math.max(since0, Math.min(...times) - 60000);
        return { messages: fresh.filter((g) => !rest.has(g)).map(out), more, changes, point: { since, snap, at: now }, listed: c.msgs.length, folders_waiting_for_refresh: waiting };
      },
      // Has Thunderbird ask the server again about every folder that counts (P19: 0.6 to 66 s a mailbox).
      async refresh(job) { const b = await box(job.a); return refreshFolders(b, b.rule.kept.map((f) => String(f.path)), job); },
      // Mail between two dates in the folders that count, with words, flags, reply lines and unsubscribe lines (link.js heads + words).
      async fetch_range(job) {
        const b = await box(job.a), a = job.args || {}, own = await ownAddrs();
        const c = await pagesQ({ accountId: b.account.id, fromDate: new Date(a.from), toDate: new Date(a.to) }, job, 200000, 120000);
        if (c.cut) throw new Error("list not complete in 120 s");
        // in one fixed order, so a big span can be given in parts: skip = the last message of the part before
        const before = (x, y) => x.date - y.date || (x.key < y.key ? -1 : x.key > y.key ? 1 : 0);
        const groups = group(b, (await withUndated(b, c.msgs, job)).filter((m) => { const t = whenOf(b, m); return t >= a.from && t < a.to; }), own)
          .sort(before).filter((g) => !a.skip || before(g, a.skip) > 0);
        let size = 0, next = null;
        const ids = groups.map((g) => g.ids[0]);
        let offl = []; try { offl = await T(messenger.desklink.offline(ids), 20000); } catch (e) { offl = ids.map(() => -1); }
        for (const [i, g] of groups.entries()) {
          await giveWay(job);
          try {
            const read = async () => { const full = await T(messenger.messages.getFull(g.ids[0], { decrypt: false }), 60000); const p = partsOf(full); g.words = wordsOf(p); Object.assign(g, linesOfFull(full)); };
            if (g.size > BIG) await bigGate(read); else await read();
          } catch (e) { g.words_error = safeErr(e); }
          g.on_this_computer = offl[i];
          size += letters(g);
          if (size >= PART && i + 1 < groups.length) { next = { date: g.date, key: g.key }; groups.length = i + 1; break; }
          await sleep(0);
        }
        return { messages: groups.map(out), next };
      },
      // Thunderbird's own search, in any folder (Trash, Junk and Drafts too).
      async search(job) {
        const b = await box(job.a), a = job.args || {}, own = await ownAddrs(), q = {};
        const f = a.folder ? folderBy(b, a.folder) : null; if (f) q.folderId = f.id; else q.accountId = b.account.id;
        if (a.sender) q.author = String(a.sender); if (a.recipient) q.recipients = String(a.recipient); if (a.subject) q.subject = String(a.subject).replace(/^(\s*re:\s*)+/i, "") || String(a.subject);      // Thunderbird keeps a subject without its "Re:"
        if (a.message_id) q.headerMessageId = stripId(a.message_id); const to = a.to ? msOf(a.to) : null;
        if (a.from) q.fromDate = new Date(msOf(a.from)); if (a.to) q.toDate = new Date(to + (a.after ? 1 : 0));      // after: that date's own too
        if (!q.folderId && Object.keys(q).length < 2) throw new Error("refused: nothing to search by");      // one folder by date is a list; the whole mailbox needs a filter
        const cap = Math.min(wantNum(a.cap, 500), 5000), list = q.folderId && !q.fromDate && Object.keys(q).every((k) => k === "folderId" || k === "toDate");
        const c = list ? await newestOf(q, cap, job, a.after ? to : null) : await pagesQ(q, job, cap, 60000);
        let l = c.msgs; if (a.counted_only) l = l.filter((m) => m.folder && b.kept.has(m.folder.id));
        // newest first, then by key, one fixed order; after: the key of the last one shown at the top date, so the next page starts just past it
        let got = group(b, await dated(b, l), own).sort((x, y) => y.date - x.date || (x.key < y.key ? -1 : x.key > y.key ? 1 : 0));
        if (a.after && a.to) got = got.filter((g) => g.date < to || (g.date === to && g.key > String(a.after)));
        return { messages: (list ? got.slice(0, cap) : got).map(out), more: c.cut || (list && got.length > cap) };
      },
      // One whole email, made safe to show; found by mailbox, Message-ID and date.
      async read(job) {
        const b = await box(job.a), a = job.args || {}, l = await findMsg(b, a.message_id, a.date); if (!l.length) throw new Error("not found");
        const m = bestCopy(b, l), full = await T(messenger.messages.getFull(m.id, { decrypt: false }), 60000), p = partsOf(full), h = full.headers || {};
        const s = safeHtml(p.html, !!a.pictures), calp = await calendarPart(m.id); await dated(b, [m]);
        return { message_id: stripId(m.headerMessageId || ""), date: whenOf(b, m), subject: headerVal(h, "subject") || m.subject || "", from: headerVal(h, "from"), to: headerVal(h, "to"), cc: headerVal(h, "cc"),
          reply_to: headerVal(h, "reply-to"), folders: l.map((x) => ({ path: String((x.folder && x.folder.path) || ""), role: roleOfFolder(x.folder, b.ctx.idRole), counts: !!(x.folder && b.kept.has(x.folder.id)) })), read: !!m.read, flagged: !!m.flagged,
          text: cut(p.plain.trim() ? p.plain : htmlText(spaced(p.html)), HTML_MAX), html: s.html, remote_pictures: s.remote_pictures, attachments: p.attachments, encrypted: p.encrypted,
          part_types: p.types, calendar: calp ? { text: calp.text, from: calp.from } : null, ...linesOfFull(full) };
      },
      // One attached file, by its part name or file name.
      async attachment(job) {
        const b = await box(job.a), a = job.args || {}, l = await findMsg(b, a.message_id, a.date); if (!l.length) throw new Error("not found");
        const m = bestCopy(b, l), atts = await T(messenger.messages.listAttachments(m.id));
        const x = atts.find((y) => (a.part && y.partName === a.part) || (!a.part && a.name && (y.name || UNNAMED) === a.name)); if (!x) throw new Error("no such attachment");
        if ((x.size || 0) > ATT_MAX) throw new Error("attachment too large");
        const f = await T(messenger.messages.getAttachmentFile(m.id, x.partName), 60000); if (f.size > ATT_MAX) throw new Error("attachment too large");
        const u = new Uint8Array(await f.arrayBuffer()); let s = ""; for (let i = 0; i < u.length; i += 32768) s += String.fromCharCode(...u.subarray(i, i + 32768));
        return { name: x.name || UNNAMED, type: String(x.contentType || ""), size: u.length, base64: btoa(s) };
      },
      // The windowless raw send (raw.js sendRawOwn over deskops.sendRaw). Ends: sent, not sent (with why), not known. Never retried.
      async send_raw(job) {
        const a = job.args || {};
        if (ctl.isCancelled(job)) return { ending: "not sent", why: "withdrawn before it started" };
        if (Number.isFinite(a.not_after) && Date.now() > a.not_after) return { ending: "not sent", why: "withdrawn: its time ran out before it started" };
        const ap = { from: String(a.from || "").toLowerCase(), to: a.to || [], cc: a.cc || [], bcc: a.bcc || [], subject: String(a.subject || ""), messageId: String(a.message_id || "") };
        let r;
        try { r = await T(messenger.deskops.sendRaw({ identity: ap.from, mime: a.mime, approved: ap, guard: guardOn() }), 150000); }
        catch (e) { return { ending: "not known", why: "no answer from Thunderbird's sender: " + safeErr(e) }; }
        if (r.error && !r.started && !r.refused) return { ending: "not sent", why: r.error };
        if (r.refused) return { ending: "not sent", why: "refused: " + r.refused };
        const info = { ms: r.ms, copy_status: r.copy_status, keeps_sent_copy: r.keeps_sent_copy, prompts: r.prompts, temp_deleted: r.temp_deleted };
        if (r.delivered) return Object.assign({ ending: "sent", note: r.error || "" }, info);
        if (/unknown|without a delivery status/.test(r.error || "")) return Object.assign({ ending: "not known", why: r.error }, info);
        return Object.assign({ ending: "not sent", why: r.error || "not delivered" }, info);
      },
      // One finished .eml file into the mailbox's Drafts folder (deskops.saveDraft). Never sends. Gives {saved, folder} or {saved: false, why}.
      async save_draft(job) {
        const a = job.args || {};
        let r;
        try { r = await T(messenger.deskops.saveDraft({ identity: String(job.a || "").toLowerCase(), path: a.path }), 120000); }
        catch (e) { return { saved: false, why: "no answer from Thunderbird's copy service: " + safeErr(e) }; }
        if (r.refused) return { saved: false, why: "refused: " + r.refused };
        if (!r.saved) return { saved: false, why: r.error || "not saved" };
        return { saved: true, folder: r.folder, ms: r.ms };
      },
      // Marks, flags, archives, moves, trash, take back, delete for good; in batches, then checks where each one ended and asks again only for the
      // missing ones (P24). On Google, take back from Archive or Trash and moves to a named folder copy, and the leftover goes once the copy is seen (P10).
      async change(job) {
        const b = await box(job.a), a = job.args || {}, own = await ownAddrs(), guard = guardOn(), kind = String(a.change || "");
        const t0all = Date.now(), items = Array.isArray(a.items) ? a.items : []; if (!items.length || items.length > 1000) throw new Error("refused: items");
        if (kind === "delete" && guard) throw new Error("refused: build guard: never delete for good while building");
        const marks = { read: ["read", true], unread: ["read", false], flag: ["flagged", true], unflag: ["flagged", false] };
        const size = Math.max(1, Math.min(50, wantNum(a.batch, marks[kind] ? 50 : 25)));
        // where each one is now
        const found = [];
        for (const it of items) {
          stop(job);
          const l = await findMsg(b, it.message_id, it.date), now = it.folder ? l.filter((m) => m.folder && String(m.folder.path) === String(it.folder)) : l;
          if (!now.length) { found.push({ it, error: "not found" }); continue; }
          // every copy is checked, not only the one named: on Google, Trash acts on the All Mail copy found by Message-ID
          if (guard && !now.concat(l).every((m) => deskMsgOk(m, own))) throw new Error("refused: build guard: not a Desk test or Assistant test message between his own addresses");
          found.push({ it, l: now, all: l });
        }
        const res = found.map((x) => ({ message_id: stripId(x.it.message_id), date: x.it.date, subject: x.l ? String(x.l[0].subject || "") : "", ok: false, error: x.error || null, before: x.all ? x.all.map((m) => String(m.folder.path)) : [] }));
        const live = found.map((x, i) => [x, res[i]]).filter(([x]) => x.l);
        if (!live.length) return { results: res, asked_again: 0 };
        // as Thunderbird dates them, since its lists go by that; one without any date: from 1970 to now
        const dates = live.flatMap(([x]) => { const t = new Date(x.l[0].date).getTime(); return Number.isFinite(t) ? [t] : [0, Date.now()]; }), fromMs = Math.min(...dates) - DAY, toMs = Math.max(...dates) + DAY;
        if (marks[kind]) {
          const [prop, value] = marks[kind], ids = live.flatMap(([x]) => x.l.map((m) => m.id));
          const ask = async (list) => { for (let i = 0; i < list.length; i += size) { stop(job); const r = await T(messenger.deskops.mark({ accountId: b.account.id, ids: list.slice(i, i + size), prop, value, guard }), 60000); if (r && r.error) throw new Error(r.error); } };
          await ask(ids);
          const check = async () => { const miss = []; for (const id of ids) { try { const m = await T(messenger.messages.get(id)); if (!!m[prop] !== value) miss.push(id); } catch (e) { /* gone: not counted */ } } return miss; };
          let miss = [], t0 = Date.now();
          do { miss = await check(); if (!miss.length) break; await sleep(3000); } while (Date.now() - t0 < 60000);
          if (miss.length) { await ask(miss); await sleep(5000); miss = await check(); }
          const missSet = new Set(miss);
          for (const [x, r] of live) { r.ok = x.l.every((m) => !missSet.has(m.id)); r.undo = { change: { read: "unread", unread: "read", flag: "unflag", unflag: "flag" }[kind] }; }
          return { results: res, asked_again: miss.length };
        }
        const google = b.kind === "google";
        const target = kind === "trash" ? folderBy(b, "trash") : kind === "archive" ? folderBy(b, "archive") : kind === "delete" ? null : folderBy(b, a.folder);
        if (kind !== "delete" && !target) throw new Error("no target folder");
        if (!["archive", "move", "trash", "take_back", "delete"].includes(kind)) throw new Error("refused: unknown change");
        // A move or take back that does not say where from takes one copy, never every label's: the Inbox one for a move, the Trash or Junk one for a take
        // back, else the only one there is. When that cannot be told, nothing is removed after the copy.
        const roleOf = (m) => roleOfFolder(m.folder, b.ctx.idRole);
        if (kind === "move" || kind === "take_back") for (const [x] of live) if (!x.it.folder) {
          const others = x.l.filter((m) => m.folder.id !== target.id), labels = others.filter((m) => !(google && b.ctx.allMail && roleOf(m) === "archive"));
          const one = labels.find((m) => (kind === "move" ? ["inbox"] : ["trash", "junk"]).includes(roleOf(m))) || (labels.length === 1 ? labels[0] : null);
          x.keep = !one; x.l = [one || bestCopy(b, labels.length ? labels : others.length ? others : x.l)];
        }
        const fromRole = (x) => roleOfFolder(x.l[0].folder, b.ctx.idRole);
        // the copy to act on: on Google, Trash takes the All Mail copy (it carries every label: cleanup.js); otherwise the counted or given copy
        const src = (x) => (google && kind === "trash" && b.ctx.allMail && x.all.find((m) => roleOfFolder(m.folder, b.ctx.idRole) === "archive")) || bestCopy(b, x.l);
        // Google: archive and trash are moves (proven); a move to a named folder and a take back are copies (a message cannot leave All Mail)
        const byCopy = google && !["archive", "trash", "delete"].includes(kind);
        const request = async (list) => {
          for (let i = 0; i < list.length; i += size) {
            stop(job); const ids = list.slice(i, i + size).map((m) => m.id);
            if (kind === "delete") await T(messenger.messages.delete(ids, true), 120000);
            else if (byCopy) await T(messenger.messages.copy(ids, target.id), 120000);
            else await T(messenger.messages.move(ids, target.id), 120000);
          }
        };
        const t1 = Date.now();
        await request(live.map(([x]) => src(x)));
        const t2 = Date.now();
        // check where each ended, with a refresh of the folders involved; ask again only for the missing ones
        const folderIds = [...new Set(live.flatMap(([x]) => x.l.map((m) => m.folder.id)).concat(target ? [target.id] : []))];
        const paths = folderIds.map((id) => b.ctx.folders.find((f) => f.id === id)).filter(Boolean).map((f) => String(f.path));
        const keepsCopy = (x) => google && b.ctx.allMail && fromRole(x) === "archive";   // All Mail always keeps its own copy
        const done = (where, x) => {
          const k = keyOf(x.l[0]), l = where.get(k) || [], at = l.map((m) => m.folder.id);
          if (kind === "delete") return !at.some((id) => x.l.some((m) => m.folder.id === id));
          const there = at.includes(target.id), leftover = x.l.some((m) => at.includes(m.folder.id) && m.folder.id !== target.id);
          return there && (byCopy || keepsCopy(x) || !leftover);
        };
        // Each folder is asked to refresh, and asked again while it has given no end signal. The look goes on beside that: it ends once every message is
        // where it should be and the target's own refresh, begun after the request, has finished (a look without that may show only Thunderbird's own
        // copy). The other folders get SOURCE_MS more, never their whole time. A target that stays silent gets its whole time, as before.
        const refreshes = [];           // per ask: the folder's part in this, when it was asked and when it ended, for the desk's log and checks
        const settle = async (limit) => {
          const t0 = Date.now(), ended = new Map(), asks = new Map(), targetPath = target ? String(target.path) : null;
          const ask = (p, n) => {
            const r = { role: roleOfFolder(b.ctx.folders.find((f) => String(f.path) === p), b.ctx.idRole), target: p === targetPath, ask: n + 1, at_ms: Date.now() - t0, end: null, end_ms: null };
            refreshes.push(r); asks.set(p, n + 1);
            refreshOne(b, p).then((how) => { r.end = how; r.end_ms = Date.now() - t0; if (how === "finished" && !ended.has(p)) ended.set(p, Date.now()); });
          };
          let where = new Map(), right = 0;
          for (;;) {
            const past = Date.now() - t0;
            for (const p of paths) if (!ended.has(p) && (asks.get(p) || 0) < ASK_AT.length && past >= ASK_AT[asks.get(p) || 0]) ask(p, asks.get(p) || 0);
            const sure = targetPath ? ended.has(targetPath) : paths.every((p) => ended.has(p)), all = paths.every((p) => ended.has(p));
            where = await look(b, folderIds, fromMs, toMs);
            if (live.every(([x]) => done(where, x))) { if (sure && !right) right = Date.now(); if (sure && (all || Date.now() - right >= SOURCE_MS)) break; if (past >= SILENT_MS) break; } else right = 0;
            if (past >= limit) break;
            await sleep(500);
          }
          return where;
        };
        let where = await settle(90000), again = 0;
        const missing = live.filter(([x]) => !done(where, x));
        if (missing.length) {
          // a message that already arrived is never asked for again, so a second request cannot make a second copy
          const absent = missing.filter(([x]) => !(where.get(keyOf(x.l[0])) || []).some((m) => target && m.folder.id === target.id));
          again = absent.length; if (absent.length) await request(absent.map(([x]) => src(x)));
          where = await settle(60000);
        }
        let leftovers = 0, removed = 0;
        for (const [x, r] of live) {
          r.ok = done(where, x); r.after = (where.get(keyOf(x.l[0])) || []).map((m) => String(m.folder.path));
          r.undo = kind === "delete" ? null : { change: "take_back", folder: String(bestCopy(b, x.l).folder.path), from: String(target.path) };
          if (byCopy && r.ok && !x.keep) {
            const left = (where.get(keyOf(x.l[0])) || []).filter((m) => x.l.some((o) => o.folder.id === m.folder.id) && m.folder.id !== target.id && !(google && b.ctx.allMail && roleOfFolder(m.folder, b.ctx.idRole) === "archive"));
            leftovers += left.length;
            // the leftover is removed only once the copy is seen; never while building (that removal is a delete for good)
            if (left.length && !guard) { try { await T(messenger.messages.delete(left.map((m) => m.id), true), 120000); removed += left.length; } catch (e) { r.leftover_error = safeErr(e); } }
          }
        }
        return { results: res, refreshes, ms: { found: t1 - t0all, request: t2 - t1, all: Date.now() - t0all }, asked_again: again, by_copy: byCopy, leftovers, leftovers_removed: removed, leftovers_kept_by_build_guard: guard ? leftovers : 0 };
      },
      // ---- calendars (deskops calendar, the kit's checked writes) ----
      async cal_calendars() { const r = await T(messenger.deskops.calList(), 30000); if (r && r.error) throw new Error(r.error); return { calendars: r }; },
      async cal_events(job) { const a = job.args || {}; const r = await T(messenger.deskops.calEvents({ calendars: a.calendars || null, from: a.from, to: a.to }), 120000); if (r && r.error) throw new Error(r.error); return r; },
      async cal_change(job) {
        const a = Object.assign({}, job.args || {}, { guard: guardOn() });
        // one that reaches people has a time by which it must have started, as a send has
        if (Number.isFinite(a.not_after) && Date.now() > a.not_after) return { saved: false, removed: false, not_taken: true, why: "withdrawn: its time ran out before it started" };
        let r; try { r = await T(messenger.deskops.calChange(a), 170000); } catch (e) { throw new Error("no answer from Thunderbird's calendar (outcome unknown): " + safeErr(e)); }
        if (r && r.error) throw new Error(r.error);
        return r;
      },
      // ---- contacts (the WebExtension address book calls) ----
      async contacts_all() {
        const out = [], books = [], synced = await T(messenger.deskops.abBooks(), 30000);
        if (synced && synced.error) throw new Error(synced.error);
        const account = new Map(synced.map((d) => [d.id, d.account]));      // the address a Google-synced book signs in with; "" for a book on this computer only
        for (const bk of await T(messenger.addressBooks.list(false))) {
          const l = await T(messenger.contacts.list(bk.id), 60000); books.push({ id: bk.id, name: bk.name, read_only: !!bk.readOnly, remote: !!bk.remote, contacts: l.length, account: account.get(bk.id) || "" });
          for (const c of l) { const v = (c.properties && c.properties.vCard) || c.vCard || ""; const f = cardFacts(v); out.push({ book_id: bk.id, id: c.id, name: f.name, emails: f.emails, phones: f.tels, vcard: v }); }
        }
        return { books, contacts: out };
      },
      async contacts_search(job) {
        const a = job.args || {}, l = await T(messenger.contacts.quickSearch(String(a.query || "")), 30000);
        return { contacts: l.slice(0, 200).map((c) => { const v = (c.properties && c.properties.vCard) || c.vCard || "", f = cardFacts(v); return { book_id: c.parentId, id: c.id, name: f.name, emails: f.emails, phones: f.tels }; }) };
      },
      // create, update, delete (keeps a copy), put_back (the kept copy again, with its own id: P29). expect (an undo's update or delete): the card as it
      // should still be; one changed since is left alone. now: the card after the write, as the address book has it.
      async contacts_write(job) {
        const a = job.args || {}, guard = guardOn(), deskCard = (v) => DESK_CONTACT.test(cardFacts(v).name);
        const vOf = (c) => (c && ((c.properties && c.properties.vCard) || c.vCard)) || "";
        const nowOf = async (id) => { try { return vOf(await T(messenger.contacts.get(id))); } catch (e) { return ""; } };      // written already: not knowing it is no failure
        if (["create", "update", "put_back"].includes(a.action) && guard && !deskCard(a.vcard)) throw new Error("refused: build guard: not a Desk test or Assistant test contact");
        if (a.action === "create" || a.action === "put_back") { const id = await T(messenger.contacts.create(a.book_id, { vCard: String(a.vcard) })); return { saved: !!id, id, now: await nowOf(id) }; }
        const cur = await T(messenger.contacts.get(a.id)); if (!cur) throw new Error("no such contact");
        if (guard && !deskCard(vOf(cur))) throw new Error("refused: build guard: not a Desk test or Assistant test contact");
        if (a.expect && cardLines(vOf(cur)) !== cardLines(a.expect)) return { saved: false, removed: false, changed_since: true, id: a.id, now: vOf(cur), book_id: cur.parentId };
        if (a.action === "update") { await T(messenger.contacts.update(a.id, { vCard: String(a.vcard) })); return { saved: true, id: a.id, kept: vOf(cur), book_id: cur.parentId, now: await nowOf(a.id) }; }
        if (a.action === "delete") { await T(messenger.contacts.delete(a.id)); return { removed: true, id: a.id, kept: vOf(cur), book_id: cur.parentId }; }
        throw new Error("refused: unknown contact action");
      },
    };
    return OPS;
  }

  // ---------- the link (link.js linkRun, kept running) ----------
  async function linkForever() {
    const jobs = new Map(), cancelled = new Set();
    let session = 0;
    const token = () => CFG.link_token, base = () => String(CFG.link_url).replace(/\/$/, "");
    const post = async (path, body, ms) => {
      const c = new AbortController(), h = setTimeout(() => c.abort(), ms || 30000);
      try {
        const r = await fetch(base() + path, { method: "POST", headers: { "Content-Type": "application/json", "X-Desk-Token": token() }, body, signal: c.signal, cache: "no-store" });
        if (!r.ok) throw new Error("server answered " + r.status);
        return await r.json();
      } finally { clearTimeout(h); }
    };
    const call = (path, o, ms) => post(path, toJson(o), ms);
    // One answer: made into text once, whatever the number of tries. One the desk cannot take, or that failed three times, ends as an error, so the desk
    // does not wait out its time. A send's answer is small and keeps its own ending: it is tried again, never replaced.
    const giveAnswer = async (res, small) => {
      let text = toJson(res); const n = text.length;
      if (!small && (n > ANSWER_MAX || (n > ANSWER_MAX / 3 && new Blob([text]).size > ANSWER_MAX))) text = toJson({ id: res.id, ok: false, error: "the answer is too large for the link" });
      for (let i = 0; i < 3; i++) { try { await post("/answer", text, 60000); return; } catch (e) { await sleep(1000 * (i + 1)); } }
      if (!small) try { await post("/answer", toJson({ id: res.id, ok: false, error: "the answer could not be handed over" }), 10000); } catch (e) { /* the desk is gone */ }
    };
    const stop = (job) => { if (cancelled.has(job.id)) throw new Error("cancelled"); };
    const upGate = { page: makeGate(UPLOADS.page), bg: makeGate(UPLOADS.bg) };
    let queues = null;
    const ctl = { stop, isCancelled: (job) => cancelled.has(job.id), queues: () => queues };
    const OPS = makeOps(ctl);
    window.deskOps = OPS;                // the door uses the same operations
    window.deskQueues = () => queues;
    async function runJob(job) {
      const t = Date.now(), res = { id: job.id, queue_ms: t - job.got };
      try {
        if (job.op !== "send_raw") stop(job);
        if (!Object.prototype.hasOwnProperty.call(OPS, job.op)) throw new Error("unknown request");
        res.value = await OPS[job.op](job); res.ok = true;
      } catch (e) { res.ok = false; res.error = safeErr(e); }
      // a send's own ending stands; anything else cancelled is reported as cancelled
      if (job.op !== "send_raw" && cancelled.has(job.id)) { res.ok = false; res.error = "Error: cancelled"; delete res.value; }
      res.ms = Date.now() - t;
      await upGate[job.lane === "bg" ? "bg" : "page"](() => giveAnswer(res, ["send_raw", "cal_change", "change", "contacts_write", "save_draft"].includes(job.op)));
      jobs.delete(job.id); cancelled.delete(job.id);
    }
    queues = makeQueues(CAP, runJob);
    for (;;) {
      // hello, then the two standing requests until the link is lost; then again
      try { await call("/hello", { version: VERSION, run_id: RUN_ID, build_guard: guardOn(), folders: folderLines }, 10000); } catch (e) { await sleep(5000); continue; }
      const mine = ++session; let lost = false;
      const poll = async (lane) => {
        let bad = 0;
        while (!lost && mine === session) {
          let r;
          try { r = await call("/poll-" + lane, {}, 40000); bad = 0; }
          catch (e) { if (++bad >= 5) { lost = true; return; } await sleep(500 * bad); continue; }
          for (const job of r.reqs || []) {
            if (job.op === "cancel") { if (jobs.has(job.target)) cancelled.add(job.target); continue; }
            job.got = Date.now(); jobs.set(job.id, job); queues.add(job);
          }
        }
      };
      await Promise.all([poll("page"), poll("bg")]);
      await sleep(2000);
    }
  }

  // ---------- the door: read-only, for the Claude app's connector (P33) ----------
  async function doorForever() {
    const gate = makeGate(DOOR_AT_ONCE), whole = (s, lo, hi, dflt) => { if (s === null || s === "") return dflt; const n = Number(s); if (!Number.isFinite(n) || n < lo || n > hi) throw new Error("bad number"); return n; };
    const X = async (name, a) => { const r = await T(a === undefined ? messenger.deskops[name]() : messenger.deskops[name](a), 30000); if (r && r.error) throw new Error(r.error); return r; };
    const job = (q, args) => ({ id: -1, a: q.get("box"), args });
    // One mailbox's list; with no box, every mailbox's together, newest first, each message with its mailbox. A mailbox that cannot answer is said so.
    const list = async (q, args) => {
      if (q.get("box")) return window.deskOps.search(job(q, args));
      const got = await Promise.all([...(await loadBoxes(false)).keys()].map((m) => window.deskOps.search({ id: -1, a: m, args }).then((r) => ({ m, r }), (e) => ({ m, e: safeErr(e) }))));
      const good = got.filter((x) => x.r), bad = got.filter((x) => x.e); if (!good.length) throw new Error(bad.length ? bad[0].e : "no such mailbox");
      const l = good.flatMap((x) => x.r.messages.map((y) => Object.assign({ mailbox: x.m }, y))).sort((x, y) => y.date - x.date);
      return Object.assign({ messages: l.slice(0, args.cap), more: l.length > args.cap || good.some((x) => x.r.more) }, bad.length ? { errors: Object.fromEntries(bad.map((x) => [x.m, x.e])) } : {});
    };
    const DOOR = {
      "/hello": async () => ({ version: VERSION, mailboxes: [...(await loadBoxes(false)).keys()] }),
      // mail newer than a point, in the folders that count, by date
      "/list": async (q) => list(q, { from: whole(q.get("since"), 0, 8.64e15, Date.now() - 2 * DAY), counted_only: true, cap: whole(q.get("cap"), 1, 2000, 500) }),
      // Drafts, Junk or Trash by date
      "/folder": async (q) => { const role = q.get("role"); if (!["drafts", "junk", "trash"].includes(role)) throw new Error("bad folder"); return list(q, { folder: role, from: Date.now() - whole(q.get("days"), 1, 366, 30) * DAY, cap: whole(q.get("cap"), 1, 2000, 200) }); },
      "/open": async (q) => window.deskOps.read(job(q, { message_id: q.get("mid"), date: whole(q.get("date"), 0, 8.64e15, 0) })),
      "/attachment": async (q) => window.deskOps.attachment(job(q, { message_id: q.get("mid"), date: whole(q.get("date"), 0, 8.64e15, 0), part: q.get("part") })),
    };
    while (!window.deskOps) await sleep(500);
    for (;;) {
      try { await X("doorOpen", { port: CFG.door_port, token: CFG.door_token }); } catch (e) { await sleep(30000); continue; }
      for (;;) {
        let n; try { n = await X("doorNext"); } catch (e) { break; }
        if (n.closed) break;
        for (const r of n.list) {
          gate(async () => {
            // gives way to the desk's page
            const w = Date.now(); while (window.deskQueues() && window.deskQueues().st.pageActive > 0 && Date.now() - w < 2000) await sleep(20);
            let status = 200, text = "";
            try { text = toJson(await DOOR[r.op](new URLSearchParams(r.query))); }
            catch (e) { const k = /^(not found|no such|bad |attachment too|refused)/.test(String(e && e.message)) ? String(e.message) : "error"; status = k === "error" ? 500 : 400; text = JSON.stringify({ error: k }); }
            try { await X("doorAnswer", { id: r.id, status, text }); } catch (e) { /* the client went away */ }
          });
        }
      }
      try { await X("doorClose"); } catch (e) { /* already closed */ }
      await sleep(5000);
    }
  }

  // Microsoft mailboxes show every folder: at start and when an account is made; what was found goes to the assistant with the next hello (decision 171)
  let folderLines = null;
  const showAll = async () => {
    let ms = [];
    try { ms = byFolders(await loadBoxes(true)); } catch (e) { /* the folders could not be read: the host alone decides this time */ }
    try { const r = await T(messenger.deskfolders.showAll(ms), 30000); folderLines = Array.isArray(r) ? r : { error: String((r && r.error) || r) }; }
    catch (e) { folderLines = { error: safeErr(e) }; }
    console.log("assistant-ops: folders: " + JSON.stringify(folderLines));
  };
  try { messenger.accounts.onCreated.addListener(() => { showAll(); }); } catch (e) { /* no such event in this Thunderbird: the server listener still catches it */ }

  (async () => {
    await showAll();
    CFG = await loadKeys();
    if (!CFG || !CFG.link_url) { window.assistantLink = "no config"; console.log("assistant-ops: no link/config.json, the assistant link is off"); return; }
    if (!CFG.link_token) { window.assistantLink = "no keys"; console.log("assistant-ops: the assistant link has no keys (none in the add-on and none kept in Thunderbird), so it is off"); return; }
    window.assistantLink = "on";
    linkForever();
    if (CFG.door_port && CFG.door_token) doorForever();
  })();
  if (typeof module !== "undefined") module.exports = { cut, toJson, partsOf, receivedOf, safeHtml, tidy, spaced, makeQueues, makeGate, snapOf, changesOf, cardFacts, cardLines, DESK_SUBJECT, makeOps };
})();
