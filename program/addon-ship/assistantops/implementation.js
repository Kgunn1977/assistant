/* deskops: the assistant's own Experiment pieces, for assistant-ops.js. Built from the test kit's proven pieces:
   - sendRaw: deskcal.sendRaw (nsIMsgSend.sendMessageFile, P16/P17/P26) with the desk's guard instead of the test-only one, Bcc from the approval,
     and deskaud's closing of an OK-only alert, only during its own send (P26).
   - mark: deskacts.mark (markMessagesRead / markMessagesFlagged on a whole list, P24).
   - calendar: deskacts calPair, serverGet, run, bringHome, calChange, calRemove, setPartstat (P22, P23) and deskaud eventPut (P30), for any writable Google
     CalDAV calendar instead of three named ones.
   - door: deskdoor (P33) with the port and paths of the desk's door and no 10-minute life.
   No address is written here: own addresses are read from Thunderbird's accounts. Nothing in Thunderbird is replaced or patched.
   Everything is inside one function: all Experiment scripts share one global. */
this.deskops = (() => {
  const { ExtensionCommon } = ChromeUtils.importESModule("resource://gre/modules/ExtensionCommon.sys.mjs");
  const { setTimeout, clearTimeout, setInterval, clearInterval } = ChromeUtils.importESModule("resource://gre/modules/Timer.sys.mjs");
  const { cal } = ChromeUtils.importESModule("resource:///modules/calendar/calUtils.sys.mjs");
  const { CalEvent } = ChromeUtils.importESModule("resource:///modules/CalEvent.sys.mjs");
  const { CalAttendee } = ChromeUtils.importESModule("resource:///modules/CalAttendee.sys.mjs");
  const Req = ChromeUtils.importESModule("resource:///modules/caldav/CalDavRequest.sys.mjs");
  const { MailServices } = ChromeUtils.importESModule("resource:///modules/MailServices.sys.mjs");
  const { NetUtil } = ChromeUtils.importESModule("resource://gre/modules/NetUtil.sys.mjs");
  const DAY = 86400000;

  const codeOf = (e) => { const r = typeof e === "number" ? e : e && typeof e.result === "number" ? e.result : null; return (r === null ? String((e && e.name) || "Error") + ": " + String((e && e.message) || e || "").slice(0, 160) : "0x" + (r >>> 0).toString(16)).replace(/[^\s@<>"']+@[^\s@<>"']+/g, "(address)"); };
  function limit(p, ms, what, onTimeout) {
    let h;
    const late = new Promise((_, rej) => { h = setTimeout(() => { try { if (onTimeout) onTimeout(); } catch (e) { /* the answer below says it */ } rej(new Error(what + ": no answer in " + ms / 1000 + " s")); }, ms); });
    return Promise.race([Promise.resolve(p), late]).finally(() => clearTimeout(h));
  }
  // His own addresses, read from Thunderbird's accounts at the moment of asking.
  function ownAll() { const s = new Set(); for (const a of MailServices.accounts.accounts) for (const i of a.identities) if (i.email) s.add(String(i.email).toLowerCase()); return s; }

  // ---------- pure parts, also run offline in Node ----------
  const DESK_SUBJECT = /^(?:(?:[Rr][Ee]|[Ff][Ww][Dd]?|Accepted|Tentative|Declined): ?)*(?:Desk|Assistant) test( |:|$)/;
  function b64bytes(s) {
    const A = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"; let bits = 0, n = 0; const out = [];
    for (const ch of String(s).replace(/[^A-Za-z0-9+/]/g, "")) { bits = ((bits << 6) | A.indexOf(ch)) & 0xffffff; n += 6; if (n >= 8) { n -= 8; out.push((bits >> n) & 255); } }
    return out;
  }
  function bytesText(bytes, charset) {
    if (/^(utf-?8|us-ascii|ascii)$/i.test(charset)) { try { return decodeURIComponent(bytes.map((b) => "%" + b.toString(16).padStart(2, "0")).join("")); } catch (e) { return null; } }
    if (/^(iso-8859-1|latin1|windows-1252)$/i.test(charset)) return String.fromCharCode(...bytes);
    return null;
  }
  // RFC 2047 words in a header; anything it cannot read stays as it was.
  function decodeWords(s) {
    return String(s).replace(/(=\?[^?\s]+\?[BbQq]\?[^?\s]*\?=)\s+(?==\?)/g, "$1").replace(/=\?([^?\s]+)\?([BbQq])\?([^?\s]*)\?=/g, (all, cs, enc, txt) => {
      const bytes = enc.toUpperCase() === "B" ? b64bytes(txt) : Array.from(txt.replace(/_/g, " ").replace(/=([0-9A-Fa-f]{2})/g, (x, h) => String.fromCharCode(parseInt(h, 16))), (c) => c.charCodeAt(0));
      const t = bytesText(bytes, cs.replace(/\*.*$/, "")); return t === null ? all : t;
    });
  }
  // A header's addresses: "a@x", "<a@x>", "Name <a@x>", "\"Name, Jr\" <a@x>", comma separated. null when one part is not plainly one address.
  function addrList(v) {
    const parts = []; let cur = "", q = false, ang = 0;
    for (const ch of String(v)) {
      if (ch === "\"") q = !q; else if (!q && ch === "<") ang++; else if (!q && ch === ">") ang--;
      if (ch === "," && !q && !ang) { parts.push(cur); cur = ""; } else cur += ch;
    }
    parts.push(cur);
    const out = [];
    for (const p of parts) {
      const s = p.trim(); if (!s) continue;
      const m = /<([^\s<>@",;:()]+@[^\s<>@",;:()]+)>$/.exec(s) || /^([^\s<>@",;:()]+@[^\s<>@",;:()]+)$/.exec(s);
      if (!m) return null; out.push(m[1].toLowerCase());
    }
    return out;
  }
  const sameSet = (a, b) => Array.isArray(a) && Array.isArray(b) && a.length === b.length && a.slice().sort().join("|") === b.slice().sort().join("|");
  // Google's version mark of an event is the whole second of its last change (Unix time + 62135683200, the same second as the event's LAST-MODIFIED; seen live 12/2, 5 of 5), so two changes in one second carry the
  // same mark and Google takes a save that names it. A mark is good only when read after its second is over, by Google's own clock (the answer's Date), one
  // second to spare. A mark of any other form is taken as it is.
  function markOver(etag, date) {
    const m = /^(?:W\/)?"?(\d{11})"?$/.exec(String(etag)); if (!m) return true;
    const now = Date.parse(String(date || "")) / 1000;
    return Number.isFinite(now) && now - (Number(m[1]) - 62135683200) >= 2;
  }
  // The desk's guard on the finished message. appr: { from, to[], cc[], bcc[], subject, messageId } as the safety gate approved them.
  // Returns { problem } or { from, to, cc, bcc, messageId }. guard: the build-time guard (made-up Desk test mail between his own addresses only).
  function deskRawCheck(mime, appr, identityEmail, own, guard) {
    const no = (problem) => ({ problem });
    if (typeof mime !== "string" || !mime || mime.length > 36000000) return no("message missing or too large");
    if (!/^[\x20-\x7e\t\r\n]*$/.test(mime)) return no("characters outside plain ASCII (the assistant sends 7-bit MIME)");
    if (/\r(?!\n)|(^|[^\r])\n/.test(mime)) return no("bare CR or LF");
    const cut = mime.indexOf("\r\n\r\n"); if (cut < 0) return no("no header block");
    if (!appr || typeof appr !== "object") return no("no approval");
    const H = {}; let last = null;
    for (const line of mime.slice(0, cut).split("\r\n")) {
      if (/^[ \t]/.test(line)) { if (!last || !line.trim()) return no("folded line without a header"); H[last] += line; continue; }
      const m = /^([A-Za-z0-9-]+):[ \t]?(.*)$/.exec(line); if (!m) return no("malformed header line");
      last = m[1].toLowerCase();
      if (last === "bcc" || /^resent-/.test(last)) return no("header not allowed: " + last);
      if (last in H) { if (["from", "to", "cc", "subject", "message-id", "date", "sender", "reply-to"].includes(last)) return no("header twice: " + last); H[last] += ", " + m[2]; continue; }
      H[last] = m[2];
    }
    for (const k of ["from", "subject", "date", "message-id", "mime-version"]) if (!(k in H)) return no("header missing: " + k);
    const from = addrList(H.from), to = "to" in H ? addrList(H.to) : [], cc = "cc" in H ? addrList(H.cc) : [];
    const bcc = (Array.isArray(appr.bcc) ? appr.bcc : []).map((a) => String(a).toLowerCase());
    if (!from || from.length !== 1) return no("From is not one address");
    if (from[0] !== String(identityEmail || "").toLowerCase()) return no("From is not the chosen mailbox");
    if (from[0] !== String(appr.from || "").toLowerCase()) return no("From is not the approved mailbox");
    if (!to || !cc) return no("To or Cc not readable as addresses");
    if (!sameSet(to, (appr.to || []).map((a) => String(a).toLowerCase())) || !sameSet(cc, (appr.cc || []).map((a) => String(a).toLowerCase()))) return no("recipients are not exactly the approved ones");
    const all = to.concat(cc, bcc);
    if (!all.length) return no("no recipient");
    if (!bcc.every((a) => /^[^\s<>@",;:()]+@[^\s<>@",;:()]+$/.test(a))) return no("Bcc not readable as addresses");
    if (new Set(all).size !== all.length) return no("a recipient twice");
    const subject = decodeWords(H.subject.replace(/\r\n(?=[ \t])/g, "")).trim();
    if (subject !== String(appr.subject || "").trim()) return no("subject is not the approved one");
    const mid = H["message-id"].trim();
    if (!/^<[^\s<>@]+@[^\s<>@]+>$/.test(mid) || mid !== String(appr.messageId || "")) return no("Message-ID is not the approved one");
    if (guard) {
      if (!own.has(from[0]) || !all.every((a) => own.has(a))) return no("build guard: an address is not one of his own");
      if (all.includes(from[0])) return no("build guard: a recipient is the sender");
      if (!DESK_SUBJECT.test(subject)) return no("build guard: subject does not start with Desk test or Assistant test");
    }
    return { from: from[0], to, cc, bcc, messageId: mid };
  }
  // What to do with a Thunderbird prompt that came up during our own send: only an OK-only alert is closed (deskaud dialogPlan with ours = false).
  // Where a draft is filed (Decisions log row 369), in Thunderbird's order: the address's own Drafts setting (nsIMsgIdentity.draftsFolderURI), then
  // the folder its account's server marks as Drafts, then a top folder named Drafts. Each step is tried alone; what each gave is said back.
  function draftsFolderFor(ident, acct, byURL, draftsFlag) {
    const tried = [];
    const step = (what, fn) => { let f = null; try { f = fn() || null; tried.push(what + (f ? ": found" : ": not found")); } catch (e) { tried.push(what + ": could not be read"); } return f; };
    let root = null;
    try { root = acct && acct.incomingServer ? acct.incomingServer.rootFolder : null; } catch (e) { root = null; }
    const uri = (() => { try { return String((ident && ident.draftsFolderURI) || ""); } catch (e) { return ""; } })();
    const folder = (uri ? step("the Drafts folder set for this address", () => byURL(uri)) : (tried.push("the Drafts folder set for this address: none set"), null))
      || (root ? step("a folder marked Drafts", () => root.getFolderWithFlags(draftsFlag)) : (tried.push("a folder marked Drafts: no account folders"), null))
      || (root ? step("a folder named Drafts", () => Array.from(root.subFolders || []).find((x) => /^drafts$/i.test(String(x.name || "")))) : (tried.push("a folder named Drafts: no account folders"), null));
    return { folder, tried };
  }

  function dialogPlan(type) { return /^alert(Check)?$/.test(type) ? "close" : "leave"; }
  // His own answer on every VEVENT of the event text (a series and its moved dates), PARTSTAT only. deskacts setPartstat, for one or more VEVENTs.
  function setPartstatAll(ics, me, status) {
    const n = (ics.match(/^BEGIN:VEVENT\r?$/gm) || []).length; if (!n) throw new Error("refused: no event");
    let hits = 0;
    const out = ics.replace(/^ATTENDEE[;:][^\r\n]*(?:\r?\n[ \t][^\r\n]*)*/gm, (block) => {
      const line = block.replace(/\r?\n[ \t]/g, "");
      if (!line.toLowerCase().endsWith(":mailto:" + me)) return block;
      hits++;
      const cut = line.length - (":mailto:" + me).length, head = line.slice(0, cut).replace(/;PARTSTAT=[^;:"]*/gi, "");
      return Array.from(head + ";PARTSTAT=" + status + line.slice(cut)).join("").match(/[\s\S]{1,70}/gu).join("\r\n ");
    });
    if (hits !== n) throw new Error("refused: not exactly one own attendee line in each event");
    return out;
  }
  const mailOf = (p) => String((p && p.id) || "").replace(/^mailto:/i, "").toLowerCase();
  // At most n letters, never ending in half a character.
  const cut = (s, n) => (s.length > n ? s.slice(0, n).replace(/[\ud800-\udbff]$/, "") : s);
  // The guests an event is to have, as bare addresses, each once; the owner, who organizes it, is not one of them.
  function guestList(guests, owner) {
    if (!Array.isArray(guests)) throw new Error("refused: guests");
    const out = [];
    for (const g of guests) {
      const l = addrList(String((g && typeof g === "object" ? g.email : g) || "").replace(/^mailto:/i, ""));
      if (!l || l.length !== 1) throw new Error("refused: a guest is not plainly one address");
      if (l[0] !== owner && !out.includes(l[0])) out.push(l[0]);
    }
    return out;
  }
  // An event's guests as it holds them: everyone but the organizer and the calendar's own address (Google lists those among the attendees).
  function guestsOf(x, me) { return x ? x.getAttendees().map(mailOf).filter((e) => e && e !== mailOf(x.organizer) && e !== me) : null; }
  // An event or series master, and every changed date of it: fn(x) on each, written back.
  function everyDate(item, fn) {
    fn(item);
    const rec = item.recurrenceInfo; if (!rec) return;
    for (const r of Array.from(rec.getExceptionIds())) { const x = rec.getExceptionFor(r).clone(); fn(x); rec.modifyException(x, false); }
  }
  // Makes x's guests exactly `want`; a guest who stays keeps the answer already given. make(address, organizer) makes an attendee. own: his addresses.
  function setGuests(x, want, me, own, make) {
    const have = guestsOf(x, me), org = mailOf(x.organizer); want = want.filter((e) => e !== org);
    const drop = have.filter((e) => !want.includes(e)), add = want.filter((e) => !have.includes(e));
    if ((drop.length || add.length) && org && !own.has(org) && org !== me) throw new Error("refused: someone else organizes this event, so its guests are not yours to change");
    for (const p of x.getAttendees()) if (drop.includes(mailOf(p)) || !want.length) x.removeAttendee(p);
    for (const e of add) x.addAttendee(make(e, false));
    if (want.length && !org) x.organizer = make(me, true);
    return { drop, add };
  }
  // The same change on a series: the master gets exactly `want`, and each changed date loses and gains the same people.
  function setGuestsAll(item, want, me, own, make) {
    const d = setGuests(item, want, me, own, make);
    if (!d.drop.length && !d.add.length) return;
    everyDate(item, (x) => { if (x !== item) setGuests(x, guestsOf(x, me).filter((e) => !d.drop.includes(e) && !d.add.includes(e)).concat(d.add), me, own, make); });
  }
  // The door's request head (deskdoor check, with the desk's paths). Returns { refuse, why } or { op, query }.
  const DOOR_OPS = ["/hello", "/list", "/folder", "/open", "/attachment"];
  function doorCheck(head, token, port) {
    const no = (refuse, why) => ({ refuse, why }), lines = head.split("\r\n"), m = /^([A-Z]+) (\/[^\s#]*) HTTP\/1\.[01]$/.exec(lines.shift());
    if (!m) return no(400, "request line");
    const H = {};
    for (const l of lines) { const x = /^([A-Za-z0-9-]+):[ \t]*(.*?)[ \t]*$/.exec(l); if (!x) return no(400, "header"); const k = x[1].toLowerCase(); if (k in H) return no(400, "header twice"); H[k] = x[2]; }
    if (H.host !== "127.0.0.1:" + port) return no(403, "host");
    if ("origin" in H || "referer" in H || Object.keys(H).some((k) => k.startsWith("sec-fetch-"))) return no(403, "web page");
    const t = String(H["x-desk-token"] || ""); let bad = t.length ^ token.length;
    for (let i = 0; i < token.length; i++) bad |= token.charCodeAt(i) ^ (i < t.length ? t.charCodeAt(i) : 0);
    if (bad || token.length < 32) return no(401, "token");
    if (m[1] !== "GET") return no(405, "method");
    if ("transfer-encoding" in H || ("content-length" in H && H["content-length"] !== "0")) return no(400, "body");
    const i = m[2].indexOf("?"), op = i < 0 ? m[2] : m[2].slice(0, i);
    if (!DOOR_OPS.includes(op)) return no(404, "path");
    return { op, query: i < 0 ? "" : m[2].slice(i + 1) };
  }
  // ---------- end of pure parts ----------

  // ---------- send ----------
  let rawSends = 0;
  // Watches for Thunderbird prompts while our own send runs; closes only an OK-only alert (deskaud handleDialog / sweep, without the offline switch).
  function dialogWatch() {
    const W = { before: new WeakSet(Array.from(Services.wm.getEnumerator(null))), seen: new WeakSet(), log: [] };
    const fileOf = (w) => { try { return String(w.document.documentURI).split(/[?#]/)[0].split("/").pop(); } catch (e) { return "closing"; } };
    const handle = (win) => {
      if (W.seen.has(win)) return; const args = win.args, type = String((args && args.promptType) || ""); if (!type) return;
      W.seen.add(win); const d = { kind: type, plan: dialogPlan(type) }; W.log.push(d);
      if (d.plan === "close") setTimeout(() => { try { win.close(); d.closed = true; } catch (e) { d.closed = false; } }, 300);
    };
    const sweep = () => { for (const w of Services.wm.getEnumerator(null)) if (!W.before.has(w) && fileOf(w) === "commonDialog.xhtml") try { handle(w); } catch (e) { /* closing */ } };
    const obs = { observe(subject) { try { if (subject && !W.before.has(subject)) handle(subject); } catch (e) { /* the sweep takes it */ } } };
    Services.obs.addObserver(obs, "common-dialog-loaded");
    const t = setInterval(sweep, 400);
    return () => { clearInterval(t); try { Services.obs.removeObserver(obs, "common-dialog-loaded"); } catch (e) { /* already off */ } return W.log; };
  }
  // One complete message, no window, exactly as deskcal.sendRaw. Always resolves. Never retried.
  async function sendRaw(a) {
    const t0 = Date.now(), out = { ok: false, started: false, delivered: false };
    const refuse = (why) => Object.assign(out, { refused: why });
    const want = String(a.identity || "").toLowerCase(); let acct = null, ident = null;
    for (const x of MailServices.accounts.accounts) for (const i of x.identities) if (!ident && String(i.email || "").toLowerCase() === want) { acct = x; ident = i; }
    if (!ident) return refuse("no such mailbox in Thunderbird");
    if (Services.io.offline) return refuse("Thunderbird is offline");
    const ok = deskRawCheck(a.mime, a.approved, ident.email, ownAll(), !!a.guard);
    if (ok.problem) return refuse(ok.problem);
    let file = null, stopWatch = null;
    const drop = () => { try { if (file && file.exists()) file.remove(false); } catch (e) { /* reported by temp_deleted */ } };
    try {
      file = Services.dirsvc.get("TmpD", Ci.nsIFile); file.append("assistantsend.eml"); file.createUnique(Ci.nsIFile.NORMAL_FILE_TYPE, 0o600);
      const os = Cc["@mozilla.org/network/file-output-stream;1"].createInstance(Ci.nsIFileOutputStream);
      os.init(file, 0x02 | 0x08 | 0x20, 0o600, 0);
      const n = os.write(a.mime, a.mime.length); os.close();
      if (n !== a.mime.length) throw new Error("short write");
      const f = Cc["@mozilla.org/messengercompose/composefields;1"].createInstance(Ci.nsIMsgCompFields);
      f.from = ok.from; f.to = ok.to.join(", "); f.cc = ok.cc.join(", "); f.bcc = ok.bcc.join(", "); f.messageId = ok.messageId;
      const st = { send: null, copy: null };
      stopWatch = dialogWatch();
      const done = new Promise((resolve) => {
        let over = false, timer = null;
        const end = (x) => { if (over) return; over = true; clearTimeout(timer); resolve(x); };
        timer = setTimeout(() => end({ error: "no answer in 120 s, sending state unknown" }), 120000);
        const listener = {
          QueryInterface: ChromeUtils.generateQI(["nsIMsgSendListener", "nsIMsgCopyServiceListener"]),
          onStartSending() {}, onSendProgress() {}, onStatus() {}, onGetDraftFolderURI() {}, onTransportSecurityError() {},
          onSendNotPerformed(id, code) { end({ error: "not performed " + codeOf(code) }); },
          onStopSending(id, code) { st.send = code; if (!Components.isSuccessCode(code)) end({ error: "send " + codeOf(code) }); },
          onStartCopy() {}, onProgress() {}, setMessageKey() {}, getMessageId() { return ""; },
          onStopCopy(code) { st.copy = code; },
        };
        rawSends++; out.started = true;      // counted before the call and never given back
        const sender = Cc["@mozilla.org/messengercompose/send;1"].createInstance(Ci.nsIMsgSend);
        const p = sender.sendMessageFile(ident, acct.key, f, file, true, false, Ci.nsIMsgSend.nsMsgDeliverNow, null, listener, null);
        Promise.resolve(p).then(() => end({}), (e) => end({ error: "send " + codeOf(e) })).then(() => setTimeout(drop, 5000));
      });
      const r = await done;
      if (r.error) out.error = r.error;
      out.delivered = st.send !== null && Components.isSuccessCode(st.send);
      out.ok = !r.error && out.delivered;
      if (!out.ok && !out.error) out.error = "ended without a delivery status";
      if (out.ok) await new Promise((res) => setTimeout(res, 6000));   // Thunderbird's own cleanup runs just after
      else if (!/unknown/.test(out.error)) { drop(); await new Promise((res) => setTimeout(res, 3000)); }   // time for a failure alert to come up and be closed
      out.copy_status = st.copy === null ? "not reported" : codeOf(st.copy);
    } catch (e) { out.error = "error " + codeOf(e); drop(); }
    if (stopWatch) out.prompts = stopWatch();
    try { out.temp_deleted = !file || !file.exists(); } catch (e) { out.temp_deleted = null; }
    try { out.keeps_sent_copy = !!ident.doFcc; } catch (e) { out.keeps_sent_copy = null; }
    out.raw_sends = rawSends; out.ms = Date.now() - t0;
    return out;
  }

  // One finished .eml file into the account's Drafts folder through Thunderbird's own copy (Decisions log row 367). It never sends: no nsIMsgSend,
  // no delivery mode, no transport is used here; the copy service only files the message. Always resolves.
  async function saveDraft(a) {
    const t0 = Date.now(), out = { ok: false, saved: false };
    const refuse = (why) => Object.assign(out, { refused: why, ms: Date.now() - t0 });
    const want = String(a.identity || "").toLowerCase(); let acct = null, ident = null;
    for (const x of MailServices.accounts.accounts) for (const i of x.identities) if (!ident && String(i.email || "").toLowerCase() === want) { acct = x; ident = i; }
    if (!ident) return refuse("no such mailbox in Thunderbird");
    const path = String(a.path || "");
    if (!/\.eml$/i.test(path)) return refuse("not an .eml file");
    let file = null;
    try { file = Cc["@mozilla.org/file/local;1"].createInstance(Ci.nsIFile); file.initWithPath(path); } catch (e) { return refuse("the file path is not usable"); }
    try { if (!file.exists() || !file.isFile()) return refuse("the file is not there"); } catch (e) { return refuse("the file could not be looked at"); }
    const found = draftsFolderFor(ident, acct, (u) => MailServices.folderLookup.getFolderForURL(u), Ci.nsMsgFolderFlags.Drafts), folder = found.folder;
    if (!folder) return refuse("this mailbox has no Drafts folder (looked for " + found.tried.join("; ") + ")");
    const done = new Promise((resolve) => {
      let over = false, timer = null;
      const end = (x) => { if (over) return; over = true; clearTimeout(timer); resolve(x); };
      timer = setTimeout(() => end({ error: "no answer in 100 s, whether it was saved is unknown" }), 100000);
      const listener = {
        QueryInterface: ChromeUtils.generateQI(["nsIMsgCopyServiceListener"]),
        onStartCopy() {}, onProgress() {}, setMessageKey() {}, getMessageId() { return ""; },
        onStopCopy(code) { end(Components.isSuccessCode(code) ? { code } : { error: "copy " + codeOf(code) }); },
      };
      try { MailServices.copy.copyFileMessage(file, folder, null, true, Ci.nsMsgMessageFlags.Read, "", listener, null); }
      catch (e) { end({ error: "copy " + codeOf(e) }); }
    });
    const r = await done;
    out.saved = !r.error; out.ok = out.saved; if (r.error) out.error = r.error;
    out.folder = String(folder.URI || "");
    out.ms = Date.now() - t0;
    return out;
  }

  // ---------- marks (deskacts.mark with the desk's guard) ----------
  const mail = (context) => ({
    async mark(a) {
      const acc = MailServices.accounts.getAccount(a.accountId);
      if (!acc || !acc.incomingServer) throw new Error("no such mailbox");
      if (!["read", "flagged"].includes(a.prop) || !Array.isArray(a.ids) || !a.ids.length || a.ids.length > 200) throw new Error("refused: input");
      const own = ownAll(), by = new Map();
      for (const id of a.ids) {
        const h = context.extension.messageManager.get(id);
        if (!h || !h.folder) throw new Error("refused: message not found");
        if (h.folder.server.key !== acc.incomingServer.key) throw new Error("refused: message of another mailbox");
        if (a.guard) {
          const addrs = addrList(h.mime2DecodedRecipients || "") || [], cc = addrList(h.ccList || "") || [], au = addrList(h.mime2DecodedAuthor || "") || [];
          if (!DESK_SUBJECT.test(String(h.mime2DecodedSubject || "")) || au.length !== 1 || !own.has(au[0]) || !addrs.concat(cc).every((x) => own.has(x))) throw new Error("refused: build guard: not a Desk test message between his own addresses");
        }
        if (!by.has(h.folder)) by.set(h.folder, []);
        by.get(h.folder).push(h);
      }
      for (const [f, hs] of by) { if (a.prop === "read") f.markMessagesRead(hs, !!a.value); else f.markMessagesFlagged(hs, !!a.value); }
      return { asked: a.ids.length, folders: by.size };
    },
  });

  // ---------- calendar ----------
  const dt = (ms) => cal.dtz.jsDateToDateTime(new Date(ms), cal.dtz.defaultTimezone);
  const msOf = (d) => (d ? Math.round(d.nativeTime / 1000) : null);
  const OK_TITLE = /^(?:Desk|Assistant) test event( |$)/;
  // deskacts calPair, for any Google CalDAV calendar. write: also not read-only, not disabled.
  function calPair(calId, write) {
    const c = cal.manager.getCalendarById(calId);
    if (!c) throw new Error("no such calendar");
    if (c.type !== "caldav") throw new Error("refused: not a Google calendar kept by Thunderbird");
    if (write && (c.readOnly || c.getProperty("disabled"))) throw new Error("refused: calendar read-only or disabled");
    if (Services.io.offline) throw new Error("refused: Thunderbird is offline");
    const top = c.wrappedJSObject || c, wrap = top.mUncachedCalendar ? top : null;
    const inner = wrap ? wrap.mUncachedCalendar.wrappedJSObject || wrap.mUncachedCalendar : top;
    const store = wrap ? wrap.mCachedCalendar : inner.mOfflineStorage;
    if (!inner.session || inner.mDisabledByDavError || !inner.checkedServerInfo || !inner.mOfflineStorage || !store) throw new Error("refused: calendar not ready (first sync not done, or switched off by an error)");
    if (!/(^|\.)(googleusercontent|google|googleapis)\.com$/.test(inner.calendarUri.host)) throw new Error("refused: not a Google calendar");
    return { c, wrap, inner, store, kind: wrap ? "wrapped" : "plain" };
  }
  // The event's address on the server: the one Thunderbird keeps for it, or the one a new event gets.
  function uriFor(inner, id, isNew) {
    if (typeof id !== "string" || !id || id.length > 300 || /[\s<>"\\]/.test(id)) throw new Error("refused: event id");
    const info = !isNew && inner.mItemInfoCache && inner.mItemInfoCache[id];
    const u = info && info.locationPath && !info.isInboxItem ? inner.makeUri(info.locationPath) : inner.makeUri(inner.getItemLocationPath({ id }));
    if (u.pathQueryRef === inner.calendarUri.pathQueryRef || !/\.ics$/i.test(u.pathQueryRef.split("?")[0])) throw new Error("refused: event address");
    return u;
  }
  async function run(req, ms, what) {
    try { return await limit(req.commit(), ms, what, () => req.channel.cancel(Cr.NS_BINDING_ABORTED)); } catch (e) {
      if (e && /no answer/.test(e.message || "")) throw e;
      throw new Error(what + ": " + (e && e.streamError ? "connection " + codeOf(e.streamError) : codeOf(e)));
    }
  }
  // The event on the server, with a mark no later change can share: read again until the mark's second is over (markOver). Without that in 12 s the
  // mark is "", which no write is checked against, so none goes.
  async function serverGet(inner, id, uri = uriFor(inner, id)) {
    const t0 = Date.now();
    for (;;) {
      const r = await readOnce(inner, id, uri);
      if (!r.exists || markOver(r.etag, r.date)) return r;
      if (Date.now() - t0 > 12000) return Object.assign(r, { etag: "" });
      await new Promise((res) => setTimeout(res, 1000));
    }
  }
  async function readOnce(inner, id, uri) {
    const r =await run(new Req.CalDavGenericRequest(inner.session, null, "GET", uri, { Accept: "text/calendar" }), 20000, "read from server");
    if (r.status === 404 || r.status === 410) return { exists: false };
    if (!r.ok) throw new Error("read from server: HTTP " + r.status);
    const parser = Cc["@mozilla.org/calendar/ics-parser;1"].createInstance(Ci.calIIcsParser);
    parser.parseString(r.text);
    const items = parser.getItems();
    if (items.length !== 1 || items[0].id !== id) throw new Error("read from server: not exactly the one event");
    const etag = r.getHeader("ETag");
    if (!etag) throw new Error("read from server: no version mark");
    return { exists: true, etag, item: items[0], text: r.text, date: r.getHeader("Date") };
  }
  async function bringHome({ wrap, inner }, id) {
    const word = (code) => (Components.isSuccessCode(code) ? "done" : codeOf(code));
    try {
      return await limit(new Promise((res) => {
        if (wrap) inner.getUpdatedItem({ id }, null, { onResult(op, code) { res(word(op ? op.status : code)); } });
        else inner.getUpdatedItem({ id }, { QueryInterface: ChromeUtils.generateQI(["calIOperationListener"]), onGetResult() {}, onOperationComplete(c, code) { res(word(code)); } }, null);
      }), 20000, "copy into Thunderbird");
    } catch (e) { return codeOf(e); }
  }
  async function noLocalChange(store, id) {
    const it = await store.getItem(id);
    if (it && (await store.getItemOfflineFlag(it))) throw new Error("refused: Thunderbird holds an unsent change of this event");
  }
  function facts(o) {
    return { id: String(o.id || ""), title: String(o.title || ""), start: msOf(o.startDate), end: msOf(o.endDate), all_day: !!(o.startDate && o.startDate.isDate),
      location: String(o.getProperty("LOCATION") || ""), description: cut(String(o.getProperty("DESCRIPTION") || ""), 4000), status: String(o.status || ""),
      organizer: mailOf(o.organizer), attendees: o.getAttendees().map((x) => ({ email: mailOf(x), status: String(x.participationStatus || ""), name: String(x.commonName || "") })),
      recurrence_id: o.recurrenceId ? msOf(o.recurrenceId) : null };
  }
  function brief(item) { if (!item) return null; return Object.assign(facts(item), { repeats: !!(item.recurrenceInfo || (item.parentItem && item.parentItem.recurrenceInfo)) }); }
  // The server's copy after a write that went through. When it cannot be read: for a write that reaches people the outcome is called unknown, so it
  // is looked for later; for his own event the write stands, without a new version mark.
  async function readBack(P, id, reaches) {
    try { return await serverGet(P.inner, id); } catch (e) {
      if (reaches) throw new Error("written, not read back (outcome unknown): " + codeOf(e));
      return { exists: true, etag: "", item: null };
    }
  }
  // Build guard: deskacts mustBeOurs, on the event and every changed date of it.
  function mustBeOurs(item) {
    const rec = item.recurrenceInfo;
    for (const x of [item].concat(rec ? Array.from(rec.getExceptionIds()).map((r) => rec.getExceptionFor(r)) : [])) {
      if (!OK_TITLE.test(String(x.title || ""))) throw new Error("refused: build guard: not a Desk test or Assistant test event");
      if (x.getAttendees().length) throw new Error("refused: build guard: the event has guests");
    }
  }
  // Build guard for an answer: a Desk test event whose organizer and guests are all his own addresses.
  function answerOurs(item, me, own) {
    const rec = item.recurrenceInfo;
    for (const x of [item].concat(rec ? Array.from(rec.getExceptionIds()).map((r) => rec.getExceptionFor(r)) : [])) {
      if (!OK_TITLE.test(String(x.title || ""))) throw new Error("refused: build guard: not a Desk test or Assistant test event");
      if (!own.has(mailOf(x.organizer)) || mailOf(x.organizer) === me || !x.getAttendees().every((p) => own.has(mailOf(p)))) throw new Error("refused: build guard: organizer or a guest is not his own address");
    }
  }
  function checkTimes(a, b, guard) {
    if (!(Number.isFinite(a) && Number.isFinite(b) && b >= a)) throw new Error("refused: times");
    if (guard && !(a > Date.now() - DAY && b - a <= 4 * 3600000 && a < Date.now() + 60 * DAY)) throw new Error("refused: build guard: times");
  }
  function applyFields(x, e, guard) {
    if (e.title !== undefined) x.title = String(e.title);
    if (e.start !== undefined || e.end !== undefined) {
      checkTimes(e.start, e.end, guard);
      const s = dt(e.start), z = dt(e.end);
      if (e.all_day) { s.isDate = true; z.isDate = true; }
      x.startDate = s; x.endDate = z;
    }
    if (e.location !== undefined) x.setProperty("LOCATION", String(e.location));
    if (e.description !== undefined) x.setProperty("DESCRIPTION", String(e.description));
  }
  function occurrenceOf(item, rid) {
    const rec = item.recurrenceInfo; if (!rec) throw new Error("refused: not a repeating event");
    for (const r of Array.from(rec.getExceptionIds())) if (msOf(r) === rid) return rec.getExceptionFor(r);
    for (const o of Array.from(rec.getOccurrences(dt(rid - 2 * DAY), dt(rid + 2 * DAY), 0))) if (msOf(o.recurrenceId) === rid) return o;
    throw new Error("refused: no such date in the series");
  }
  const parseOne = (text) => { const p = Cc["@mozilla.org/calendar/ics-parser;1"].createInstance(Ci.calIIcsParser); p.parseString(String(text)); const l = p.getItems(); if (l.length !== 1) throw new Error("refused: not exactly one event in the text"); return l[0]; };
  const newId = () => Services.uuid.generateUUID().toString().slice(1, -1);
  // The Google mailbox whose own calendar this is: Google's CalDAV address is .../caldav/v2/<calendar id>/events, and a
  // mailbox's own calendar has the mailbox's address as its id. "" for any other calendar. (Not yet seen on his real calendars.)
  function ownerOf(c) {
    try { const m = /\/caldav\/v2\/([^/?#]+)\//.exec(String((c.uri && c.uri.spec) || "")); const id = m ? decodeURIComponent(m[1]).toLowerCase() : ""; return /^[^\s@]+@[^\s@]+$/.test(id) ? id : ""; } catch (e) { return ""; }
  }
  // His own address that organizes an event with guests on this calendar: the calendar's owner, or the address Thunderbird keeps for it.
  function organizerOf(c) {
    const own = ownAll(), l = [ownerOf(c)];
    try { l.push(mailOf({ id: c.getProperty("organizerId") })); } catch (e) { /* none kept */ }
    return l.find((x) => x && own.has(x)) || "";
  }
  const person = (email, organizer) => { const p = new CalAttendee(); p.id = "mailto:" + email; if (organizer) p.isOrganizer = true; else { p.participationStatus = "NEEDS-ACTION"; p.role = "REQ-PARTICIPANT"; p.rsvp = "TRUE"; } return p; };   // deskcal att
  function guestPlan(c, guests) {
    const me = organizerOf(c); if (!me) throw new Error("refused: no address of yours is known for this calendar, so no one can be invited from it");
    return { want: guestList(guests, me), me };
  }
  const NEEDS_SEND = "the event has guests: it needs a draft and your Send";
  // An event, or any date of its series, that has guests: changing or removing it reaches them, so it needs the owner's Send.
  function hasGuests(item) {
    const rec = item.recurrenceInfo;
    return [item].concat(rec ? Array.from(rec.getExceptionIds()).map((r) => rec.getExceptionFor(r)) : []).some((x) => x.getAttendees().length > 0);
  }

  const calendar = {
    async calList() {
      return cal.manager.getCalendars().map((c) => {
        let kind = "other"; try { const top = c.wrappedJSObject || c; kind = c.type !== "caldav" ? c.type : top.mUncachedCalendar ? "wrapped" : "plain"; } catch (e) { /* stays other */ }
        return { id: c.id, name: c.name, type: c.type, kind, read_only: !!c.readOnly, disabled: !!c.getProperty("disabled"), owner: ownerOf(c) };
      });
    },
    // Events between two dates, each date of a series on its own, as Thunderbird holds them (deskcal.countEvents' call).
    async calEvents(a) {
      const f = Ci.calICalendar.ITEM_FILTER_TYPE_EVENT | Ci.calICalendar.ITEM_FILTER_CLASS_OCCURRENCES, out = [], errors = [];
      const want = Array.isArray(a.calendars) && a.calendars.length ? new Set(a.calendars) : null;
      for (const c of cal.manager.getCalendars()) {
        if ((want && !want.has(c.id)) || c.getProperty("disabled")) continue;
        try {
          const items = await limit(c.getItemsAsArray(f, 0, dt(a.from), dt(a.to)), 60000, "events");
          let cache = null; try { const top = c.wrappedJSObject || c, inner = top.mUncachedCalendar ? top.mUncachedCalendar.wrappedJSObject || top.mUncachedCalendar : top; cache = inner.mItemInfoCache || null; } catch (e) { /* no version marks */ }
          for (const o of items) out.push(Object.assign(facts(o), { calendar: c.id, calendar_owner: ownerOf(c), repeats: !!(o.parentItem && o.parentItem.recurrenceInfo), etag: (cache && cache[o.id] && cache[o.id].etag) || "" }));
        } catch (e) { errors.push({ calendar: c.id, error: codeOf(e) }); }
      }
      return { events: out, errors };
    },
    // action: add, edit, remove, put_back, answer. Writes are checked against the version shown (If-Match); a delete reads the event again first.
    async calChange(a) {
      const own = ownAll(), guard = !!a.guard;
      if (a.action === "add") {
        const P = calPair(a.calendar, true), me = organizerOf(P.c), e = a.event || {};
        let ev;
        if (a.ics) {
          ev = parseOne(a.ics).clone();
          if (!a.keep_guests) everyDate(ev, (x) => { for (const p of x.getAttendees()) x.removeAttendee(p); x.organizer = null; });      // a moved date has its own guests
          if (a.new_id) ev.id = newId();
        } else {
          ev = new CalEvent(); ev.id = newId(); applyFields(ev, e, guard);
          if (typeof e.id === "string" && e.id) ev.id = e.id;      // the desk's own id, so it can find it again
          if (e.guests && e.guests.length) {
            if (!a.keep_guests) return { saved: false, has_guests: true, found_by: NEEDS_SEND };
            setGuests(ev, guestPlan(P.c, e.guests).want, me, own, person);
          }
        }
        if (!ev.id) ev.id = newId();
        if (guard) { mustBeOurs(ev); checkTimes(msOf(ev.startDate), msOf(ev.endDate), true); }
        const id = ev.id, saved = async (now, more) => Object.assign({ saved: now.exists, id, home: await bringHome(P, id), etag: now.etag || "", server: brief(now.item), guests: guestsOf(now.item, me) }, more);
        // an event already there under this id is the answer, never a second one: looked for before the write, and again when the write fails
        if (a.ics || e.id) { const cur = await serverGet(P.inner, id); if (cur.exists) return await saved(cur, { already_there: true }); }
        let r = null, lost = null;
        try { r = await run(new Req.CalDavItemRequest(P.inner.session, null, uriFor(P.inner, id, true), ev, "*"), 30000, "add (outcome unknown)"); } catch (x) { lost = x; }
        if (!r || !r.ok) {
          let cur = null; try { cur = await serverGet(P.inner, id); } catch (x) { /* still not known */ }
          if (cur && cur.exists) return await saved(cur, { already_there: true });
          throw lost || new Error("add: HTTP " + r.status + (cur ? "" : " (outcome unknown)"));
        }
        return await saved(await readBack(P, id, !!a.keep_guests), {});
      }
      if (a.action === "edit") {
        const P = calPair(a.calendar, true), { inner, store } = P, id = a.id;
        if (!a.base || a.base === "*") throw new Error("refused: no version mark");
        await noLocalChange(store, id);
        const cur = await serverGet(inner, id);
        if (!cur.exists) return { saved: false, changed_on_server: true, found_by: "gone from the server" };
        if (guard) mustBeOurs(cur.item);
        const e = a.event || {}, me = organizerOf(P.c);
        if (!a.guests_ok && (hasGuests(cur.item) || (e.guests && e.guests.length))) return { saved: false, has_guests: true, found_by: NEEDS_SEND };
        const changed = async (foundBy, n) => ({ saved: false, changed_on_server: true, id, found_by: foundBy, home: n.exists ? await bringHome(P, id) : "gone", etag: n.etag || "", server: brief(n.item) });
        if (cur.etag !== a.base) return await changed("version check", cur);
        const nu = cur.item.clone();
        if (a.occurrence !== undefined && a.occurrence !== null) {
          const o = occurrenceOf(nu, a.occurrence);
          if (a.remove_date) nu.recurrenceInfo.removeOccurrenceAt(o.recurrenceId);
          else {
            const x = o.clone(); applyFields(x, e, guard);
            if (a.guests_ok && e.guests) setGuests(x, guestPlan(P.c, e.guests).want, me, own, person);
            nu.recurrenceInfo.modifyException(x, false);
          }
        } else {
          applyFields(nu, e, guard);
          if (a.guests_ok && e.guests) setGuestsAll(nu, guestPlan(P.c, e.guests).want, me, own, person);
        }
        if (guard) mustBeOurs(nu);
        nu.generation = (nu.generation || 0) + 1;
        const r = await run(new Req.CalDavItemRequest(inner.session, null, uriFor(inner, id), nu, a.base), 30000, "save (outcome unknown)");
        if (r.conflict) return await changed("Google refused the save, HTTP " + r.status, await serverGet(inner, id));
        if (!r.ok) throw new Error("save: HTTP " + r.status);
        // read back first: Thunderbird's own copy and mark are then taken after that second too
        let now, home; try { now = await readBack(P, id, !!a.guests_ok); } finally { home = await bringHome(P, id); }
        if (!now.exists) return { saved: false, changed_on_server: true, id, found_by: "gone from the server", kept: cur.text };
        // an edit of one date answers with that date as the server has it
        let one = now.item;
        if (a.occurrence !== undefined && a.occurrence !== null && !a.remove_date && one) try { one = occurrenceOf(one, a.occurrence); } catch (x) { if (a.guests_ok) throw new Error("written, but that date is not in the server's copy (outcome unknown)"); }
        return { saved: true, id, home, etag: now.etag || "", server: brief(one), guests: guestsOf(one, me), kept: cur.text };
      }
      if (a.action === "remove") {
        const P = calPair(a.calendar, true), { inner, store } = P, id = a.id;
        // read again right before deleting; delete only if unchanged since it was shown (Google does not refuse a stale delete: P22)
        const cur = await serverGet(inner, id);
        if (!cur.exists) return { removed: false, gone: true, found_by: "already gone from the server" };
        if (guard) mustBeOurs(cur.item);
        if (!a.guests_ok && hasGuests(cur.item)) return { removed: false, has_guests: true, found_by: NEEDS_SEND };
        if (!a.base || cur.etag !== a.base) return { removed: false, changed_since_shown: true, etag: cur.etag, server: brief(cur.item) };
        await noLocalChange(store, id);
        if (a.occurrence !== undefined && a.occurrence !== null) {
          const nu = cur.item.clone(); nu.recurrenceInfo.removeOccurrenceAt(occurrenceOf(nu, a.occurrence).recurrenceId); nu.generation = (nu.generation || 0) + 1;
          const r = await run(new Req.CalDavItemRequest(inner.session, null, uriFor(inner, id), nu, cur.etag), 30000, "remove date (outcome unknown)");
          if (r.conflict) return { removed: false, changed_on_server: true, found_by: "Google refused, HTTP " + r.status };
          if (!r.ok) throw new Error("remove date: HTTP " + r.status);
          // etag: the version this left, which an undo (restore) is checked against
          const now = await readBack(P, id, false), home = await bringHome(P, id);
          return { removed: true, date_only: true, id, home, etag: now.etag || "", server: brief(now.item), kept: cur.text, kept_etag: cur.etag };
        }
        const r = await run(new Req.CalDavDeleteItemRequest(inner.session, null, uriFor(inner, id), cur.etag), 30000, "delete (outcome unknown)");
        if (r.conflict) return { removed: false, changed_on_server: true, found_by: "Google refused the delete, HTTP " + r.status };
        if (!r.ok) throw new Error("delete: HTTP " + r.status);
        let gone = null; try { gone = !(await serverGet(inner, id)).exists; } catch (e) { /* Google took the delete; the kept copy below must reach the desk */ }
        await bringHome(P, id);
        return { removed: true, id, gone, kept: cur.text, kept_etag: cur.etag, local_gone: !(await store.getItem(id)) };
      }
      if (a.action === "put_back") {
        // deskaud eventPut: the kept text again, with its own id, only where no event is (If-None-Match: *). Never overwrites.
        const P = calPair(a.calendar, true), it = parseOne(a.text);
        if (guard) mustBeOurs(it);
        const uri = uriFor(P.inner, it.id, true);
        const r = await run(new Req.CalDavGenericRequest(P.inner.session, null, "PUT", uri, { "If-None-Match": "*" }, String(a.text), "text/calendar; charset=utf-8"), 30000, "put back (outcome unknown)");
        const now = await serverGet(P.inner, it.id, uri), home = now.exists ? await bringHome(P, it.id) : "not there";
        // "there" alone is not put back: for one removed date the series is there all along
        return { http: r.status, accepted: !!r.ok, saved: !!r.ok && now.exists, there: now.exists, id: it.id, etag: now.etag || "", home };
      }
      if (a.action === "restore") {
        // undo of an edit: the copy kept before the edit goes back whole (repeats and moved dates too), over the version the edit left, only if
        // that is still the version on Google (If-Match); same id.
        const P = calPair(a.calendar, true), id = a.id, it = parseOne(a.text);
        if (it.id !== id) throw new Error("refused: the kept copy is another event");
        if (!a.base || a.base === "*") throw new Error("refused: no version mark");
        if (guard) mustBeOurs(it);
        await noLocalChange(P.store, id);
        const cur = await serverGet(P.inner, id);
        if (!cur.exists) return { saved: false, changed_on_server: true, found_by: "gone from the server" };
        if (guard) mustBeOurs(cur.item);
        if (cur.etag !== a.base) return { saved: false, changed_on_server: true, found_by: "version check", etag: cur.etag, server: brief(cur.item) };
        const r = await run(new Req.CalDavGenericRequest(P.inner.session, null, "PUT", uriFor(P.inner, id), { "If-Match": cur.etag }, String(a.text), "text/calendar; charset=utf-8"), 30000, "restore (outcome unknown)");
        if (r.conflict) return { saved: false, changed_on_server: true, found_by: "Google refused the save" };
        if (!r.ok) throw new Error("restore: HTTP " + r.status);
        const now = await readBack(P, id, false);
        return { saved: true, id, etag: now.etag || "", server: brief(now.item), home: await bringHome(P, id) };
      }
      if (a.action === "answer") {
        // deskacts ownAnswer: only his own PARTSTAT, with If-Match, then the server read again
        if (!["ACCEPTED", "TENTATIVE", "DECLINED"].includes(a.status)) throw new Error("refused: answer");
        const P = calPair(a.calendar, true), id = a.id, me = String(a.me || P.c.name || "").toLowerCase();
        const cur = await serverGet(P.inner, id);
        if (!cur.exists) return { saved: false, gone: true };
        if (guard) answerOurs(cur.item, me, own);
        if (!cur.etag || (a.base && cur.etag !== a.base)) return { saved: false, changed_on_server: true, found_by: "version check", etag: cur.etag, server: brief(cur.item) };
        const text = setPartstatAll(cur.text, me, a.status);
        const r = await run(new Req.CalDavGenericRequest(P.inner.session, null, "PUT", uriFor(P.inner, id), { "If-Match": cur.etag }, text, "text/calendar; charset=utf-8"), 30000, "answer (outcome unknown)");
        if (r.conflict) return { saved: false, changed_on_server: true, found_by: "Google refused the save" };
        if (!r.ok) throw new Error("answer: HTTP " + r.status);
        const now = await readBack(P, id, false);
        return { saved: true, id, kept: cur.text, etag: now.etag || "", server: brief(now.item), home: await bringHome(P, id) };
      }
      throw new Error("refused: unknown calendar action");
    },
  };

  // ---------- door (deskdoor, with the desk's port and paths, open while the add-on runs) ----------
  const MAX_HEAD = 8192, MAX_CONNS = 20, HEAD_MS = 10000, ANSWER_MS = 90000;
  const WORDS = { 200: "OK", 400: "Bad Request", 401: "Unauthorized", 403: "Forbidden", 404: "Not Found", 405: "Method Not Allowed", 500: "Internal Error", 503: "Busy", 504: "Timeout" };
  let D = null;
  function send(c, status, text) {
    if (!c.out) return;
    const out = c.out; c.out = null; clearTimeout(c.timer); D && D.waiting.delete(c.id);
    const s = Cc["@mozilla.org/io/string-input-stream;1"].createInstance(Ci.nsIStringInputStream);
    s.setUTF8Data("HTTP/1.1 " + status + " " + (WORDS[status] || "Error") + "\r\nContent-Type: application/json; charset=utf-8\r\nCache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\nConnection: close\r\n\r\n" + text);
    c.sending = true;
    c.timer = setTimeout(() => drop(c), 60000);
    NetUtil.asyncCopy(s, out, () => { clearTimeout(c.timer); try { c.input.close(); } catch (e) { /* closed by the client */ } c.over = true; if (c.home) c.home.conns.delete(c); });
  }
  function drop(c) {
    clearTimeout(c.timer); if (c.over) return; c.over = true; c.out = null;
    if (c.home) { c.home.conns.delete(c); c.home.waiting.delete(c.id); }
    try { c.transport.close(Cr.NS_ERROR_ABORT); } catch (e) { /* already closed */ }
  }
  function refuseConn(c, r) { send(c, r.refuse, JSON.stringify({ error: r.why })); }
  function accept(transport) {
    if (!D || D.conns.size >= MAX_CONNS || transport.host !== "127.0.0.1") { transport.close(Cr.NS_ERROR_ABORT); return; }
    const home = D, c = { id: ++home.seq, home, transport, buf: "", over: false, input: transport.openInputStream(0, 0, 0).QueryInterface(Ci.nsIAsyncInputStream), out: transport.openOutputStream(0, 0, 0) };
    home.conns.add(c); c.timer = setTimeout(() => drop(c), HEAD_MS);
    const reader = { QueryInterface: ChromeUtils.generateQI(["nsIInputStreamCallback"]), onInputStreamReady(stream) {
      if (D !== home || c.over || !c.out) return;
      try {
        const n = stream.available();
        if (n > 0) { const s = Cc["@mozilla.org/scriptableinputstream;1"].createInstance(Ci.nsIScriptableInputStream); s.init(stream); c.buf += s.read(Math.min(n, MAX_HEAD + 4)); }
        const end = c.buf.indexOf("\r\n\r\n");
        if (end < 0 && c.buf.length > MAX_HEAD) { refuseConn(c, { refuse: 400, why: "too long" }); return; }
        if (end < 0) { stream.asyncWait(reader, 0, 0, Services.tm.mainThread); return; }
        const r = doorCheck(c.buf.slice(0, end), home.token, home.port); c.buf = "";
        if (r.refuse) { refuseConn(c, r); return; }
        clearTimeout(c.timer); c.timer = setTimeout(() => send(c, 504, '{"error":"no answer in time"}'), ANSWER_MS);
        home.waiting.set(c.id, c); home.queue.push({ id: c.id, op: r.op, query: r.query }); hand();
      } catch (e) { drop(c); }
    } };
    c.input.asyncWait(reader, 0, 0, Services.tm.mainThread);
  }
  function hand() { if (D && D.pull && D.queue.length) { const p = D.pull; D.pull = null; p(D.queue.splice(0)); } }
  function closeDoor(why) {
    if (!D) return; const d = D; D = null;
    try { d.socket.close(); } catch (e) { /* already closed */ }
    try { Services.io.removeBlockedLocalPort(d.port); } catch (e) { /* not in this version */ }
    for (const c of [...d.conns]) if (!c.sending || why === "unload") drop(c);
    if (d.pull) d.pull(null);
  }

  // ---------- address books: the account each Google-synced (CardDAV) book signs in with ----------
  const books = {
    async abBooks() {
      const out = [];
      for (const dir of MailServices.ab.directories) {
        if (dir.dirType !== Ci.nsIAbManager.CARDDAV_DIRECTORY_TYPE) continue;
        out.push({ id: dir.UID, key: dir.dirPrefId, account: dir.getStringValue("carddav.username", ""), url: dir.getStringValue("carddav.url", "") });
      }
      return out;
    },
  };
  const door = {
    async doorOpen(a) {
      if (D) throw new Error("refused: already open");
      if (!/^[\w-]{32,100}$/.test(String(a.token || ""))) throw new Error("refused: no usable token");
      const port = Number(a.port); if (!Number.isInteger(port) || port < 1024 || port > 65535) throw new Error("refused: port");
      const socket = Cc["@mozilla.org/network/server-socket;1"].createInstance(Ci.nsIServerSocket);
      socket.initSpecialConnection(port, Ci.nsIServerSocket.KeepWhenOffline | Ci.nsIServerSocket.LoopbackOnly, 20);
      D = { socket, port, token: a.token, seq: 0, conns: new Set(), waiting: new Map(), queue: [], pull: null };
      try { Services.io.addBlockedLocalPort(port); } catch (e) { /* only keeps Thunderbird's own pages from reaching the door */ }
      try { socket.asyncListen({ QueryInterface: ChromeUtils.generateQI(["nsIServerSocketListener"]), onSocketAccepted(s, t) { try { accept(t); } catch (e) { try { t.close(Cr.NS_ERROR_ABORT); } catch (e2) { /* closed */ } } }, onStopListening() {} }); } catch (e) { closeDoor("listen failed"); throw e; }
      return { open: true, port: socket.port };
    },
    async doorNext() {
      if (!D) return { closed: true };
      if (D.pull) throw new Error("refused: already asked");
      const l = await new Promise((res) => { const d = D; d.pull = res; setTimeout(() => { if (d.pull === res) { d.pull = null; res([]); } }, 5000); hand(); });
      return l === null ? { closed: true } : { closed: false, list: l };
    },
    async doorAnswer(a) { const c = D && D.waiting.get(a.id); if (!c) return { sent: false }; send(c, a.status in WORDS ? a.status : 500, String(a.text)); return { sent: true }; },
    async doorClose() { closeDoor("asked"); return { closed: true }; },
  };

  // Plain errors from an Experiment reach the add-on without their text, so every answer is { error } or the result.
  const safe = (o) => Object.fromEntries(Object.entries(o).map(([k, fn]) => [k, async (...a) => { try { return await fn(...a); } catch (e) { return { error: codeOf(e) }; } }]));
  const cls = class extends ExtensionCommon.ExtensionAPI {
    getAPI(context) { context.callOnClose({ close: () => closeDoor("unload") }); return { deskops: Object.assign(safe({ sendRaw, saveDraft }), safe(mail(context)), safe(calendar), safe(books), safe(door)) }; }
    onShutdown() { closeDoor("unload"); }
  };
  cls.offlineParts = { markOver, guestList, guestsOf, setGuests, setGuestsAll, cut, deskRawCheck, decodeWords, addrList, dialogPlan, draftsFolderFor, setPartstatAll, doorCheck };   // for the offline tests only
  return cls;
})();
