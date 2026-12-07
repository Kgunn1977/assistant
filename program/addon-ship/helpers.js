// The helpers assistant-ops.js uses, and what those need; loaded before it. Nothing here runs on its own.
const CALL_MS = 30000;          // how long a call to Thunderbird may take unless said otherwise
const RUN_ID = String(Date.now());
const DAY = 86400000;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
function errText(e) { return String((e && e.name) || "Error") + ": " + String((e && e.message) || e).slice(0, 120); }
// Race any promise against a 30 s timeout so nothing hangs silently.
function T(p, ms) {
  let h;
  const to = new Promise((_, rej) => { h = setTimeout(() => rej(new Error("timeout: no answer in " + ((ms || CALL_MS) / 1000) + " s")), ms || CALL_MS); });
  return Promise.race([Promise.resolve(p), to]).finally(() => clearTimeout(h));
}
function authorAddr(a) { const m = /<([^>]+)>/.exec(String(a || "")); return String(m ? m[1] : a || "").trim().toLowerCase(); }
function headerVal(h, name) { const v = h && h[name]; return Array.isArray(v) ? v.join(" ") : (typeof v === "string" ? v : ""); }
function stripId(s) { return String(s || "").replace(/^<|>$/g, ""); }
function walkParts(p, cb) { if (!p) return; cb(p); for (const c of p.parts || []) walkParts(c, cb); }
function htmlText(h) { const d = new DOMParser().parseFromString(String(h || ""), "text/html"); for (const x of d.querySelectorAll("style,script,title")) x.remove(); return d.documentElement.textContent; }

// ---------- folders ----------
const PAT = {
  inbox: /^inbox$/i,
  trash: /^(trash|deleted items|deleted messages|deleted|bin|recycle bin)$/i,
  junk: /^(junk|spam|junk e-?mail|junk mail|bulk mail)$/i,
  sent: /^(sent|sent items|sent mail|sent messages)$/i,
  drafts: /^(drafts?)$/i,
  archive: /^(all mail|archive|archives|archived)$/i,
};
const USE_OF = { inbox: "inbox", trash: "trash", junk: "junk", sent: "sent", drafts: "drafts", archive: "archives" };
const ROLES = Object.keys(PAT);
function usesOf(f) { return Array.isArray(f.specialUse) ? f.specialUse : (f.type ? [f.type] : []); }
function lastSeg(f) { const s = String(f.path || f.name || "").split("/").filter(Boolean).pop() || f.name || ""; return s.trim(); }
async function foldersOf(account) {
  const byId = new Map();
  const walk = (list) => { for (const f of list || []) { if (!f || f.isRoot) { if (f && f.subFolders) walk(f.subFolders); continue; } byId.set(f.id, f); if (f.subFolders) walk(f.subFolders); } };
  if (Array.isArray(account.folders)) walk(account.folders);
  const root = account.rootFolder;
  if (root) {
    walk(root.subFolders);
    try { walk(await T(messenger.folders.getSubFolders(root.id, true))); } catch (e) { /* keep what we have */ }
  }
  return Array.from(byId.values());
}
// Pick one folder per role: special use first, then name pattern (last path segment); shortest path wins ties.
function pickRoles(folders) {
  const out = {};
  for (const role of ROLES) {
    const su = folders.filter((f) => usesOf(f).includes(USE_OF[role]));
    if (su.length) { out[role] = { f: su.sort((a, b) => String(a.path).length - String(b.path).length)[0], how: "specialUse" }; continue; }
    const nm = folders.filter((f) => PAT[role].test(lastSeg(f)) || PAT[role].test(String(f.name || "")));
    if (role === "archive") {
      const all = nm.filter((f) => /^all mail$/i.test(lastSeg(f)));
      const pickFrom = all.length ? all : nm;
      if (pickFrom.length) { out[role] = { f: pickFrom.sort((a, b) => String(a.path).length - String(b.path).length)[0], how: all.length ? "name (all mail)" : "name" }; continue; }
    } else if (nm.length) { out[role] = { f: nm.sort((a, b) => String(a.path).length - String(b.path).length)[0], how: "name" }; continue; }
    out[role] = { f: null, how: "none" };
  }
  return out;
}
function idRoleMap(roles) { const m = {}; for (const r of ROLES) if (roles[r].f) m[roles[r].f.id] = r; return m; }
function roleOfFolder(f, idRole) { return (f && idRole[f.id]) || "other"; }

// Build a per-account context.
async function ctxOf(account, label) {
  const folders = await foldersOf(account);
  const roles = pickRoles(folders);
  const idRole = idRoleMap(roles);
  const gmailLike = folders.some((x) => /^\/?\[(Gmail|Google Mail)\]/i.test(x.path || ""));
  const allMail = !!(roles.archive.f && /^all mail$/i.test(lastSeg(roles.archive.f)));
  return { account, label, folders, roles, idRole, gmailLike, allMail };
}

// ---------- which folders count ----------
const STD_OUT = /^(drafts?|junk|spam|junk e-?mail|junk mail|bulk mail|trash|bin|recycle bin|deleted|deleted items|deleted messages|templates|outbox)$/i;
const MS_MARK = /^(sync issues|conversation history|journal)$/i;
// Showing only subscribed folders hides those three; Outlook's own Sent Items beside an Archive, Deleted Items or Junk Email folder marks it too (decision 195)
const MS_SENT = /^sent items$/i, MS_PAIR = /^(archive|deleted items|junk email)$/i;
const MS_OUT = /^(calendar|contacts|journal|notes|tasks|sync issues|conversation history|rss|rss feeds|rss subscriptions)$/i;
const USE_OUT = ["drafts", "junk", "trash", "templates", "outbox"];
// Subfolders of a left-out folder are left out too (a folder that was deleted sits under Trash). Only counts and standard names leave this function's callers.
function folderRule(folders, gmailLike) {
  const real = folders.filter((f) => !f.isVirtual && !f.isUnified && !f.isTag);
  const segs = (f) => String(f.path || "").split("/").filter(Boolean);
  const top = real.filter((f) => segs(f).length === 1).map(lastSeg);
  const microsoft = !gmailLike && (top.some((n) => MS_MARK.test(n)) || (top.some((n) => MS_SENT.test(n)) && top.some((n) => MS_PAIR.test(n))));
  // a standard name counts only at the top level, directly under [Gmail], or directly under INBOX
  const stdPlace = (f) => { const p = segs(f); return p.length === 1 || (p.length === 2 && /^(\[Gmail\]|\[Google Mail\]|INBOX)$/i.test(p[0])); };
  const outStd = real.filter((f) => usesOf(f).some((u) => USE_OUT.includes(u)) || (stdPlace(f) && STD_OUT.test(lastSeg(f)))
    || (microsoft && segs(f).length === 1 && MS_OUT.test(lastSeg(f))));
  const outIds = new Set(outStd.map((f) => f.id));
  const outPaths = outStd.map((f) => String(f.path) + "/");
  const outSub = real.filter((f) => !outIds.has(f.id) && outPaths.some((p) => String(f.path).startsWith(p)));
  for (const f of outSub) outIds.add(f.id);
  const names = outStd.map((f) => { const n = lastSeg(f); if (STD_OUT.test(n) || MS_OUT.test(n)) return n; return "(special use: " + usesOf(f).filter((u) => USE_OUT.includes(u)).join("+") + ")"; });
  return { microsoft, kept: real.filter((f) => !outIds.has(f.id)), names, subCount: outSub.length, notReal: folders.length - real.length };
}

// ---------- lists and messages ----------
async function mailAccounts() { return (await T(messenger.accounts.list(true))).map((a, i) => ({ a, label: "A" + (i + 1) })).filter((x) => String(x.a.type) !== "none"); }
// Paged collect. Returns {msgs, pages, firstMs, truncated, ms}.
async function collectAll(res, opt) {
  const cap = (opt && opt.cap) || 100000, maxMs = (opt && opt.maxMs) || 120000;
  const t0 = Date.now();
  const msgs = []; let pages = 0, firstMs = null, truncated = false;
  for (;;) {
    pages++; if (firstMs === null) firstMs = Date.now() - t0;
    for (const m of res.messages) msgs.push(m);
    if (!res.id) break;
    if (msgs.length >= cap || Date.now() - t0 > maxMs) { truncated = true; try { await messenger.messages.abortList(res.id); } catch (e) { /* ignore */ } break; }
    res = await T(messenger.messages.continueList(res.id));
  }
  return { msgs, pages, firstMs, truncated, ms: Date.now() - t0 };
}
const Q = (q) => T(messenger.messages.query(Object.assign({ messagesPerPage: 100, autoPaginationTimeout: 0 }, q)));
async function runQuery(q, opt) { const t0 = Date.now(); const res = await Q(q); const firstCallMs = Date.now() - t0; const c = await collectAll(res, opt); c.firstMs = firstCallMs; return c; }
async function partText(msgId, wantType, wantName) {
  const atts = await T(messenger.messages.listAttachments(msgId));
  for (const a of atts) {
    if ((wantType && String(a.contentType || "").toLowerCase().startsWith(wantType)) || (wantName && String(a.name || "").toLowerCase().endsWith(wantName))) {
      const f = await T(messenger.messages.getAttachmentFile(msgId, a.partName)); return { text: await f.text(), from: "attachment" };
    }
  }
  const full = await T(messenger.messages.getFull(msgId)); let found = null;
  walkParts(full, (p) => { if (!found && String(p.contentType || "").toLowerCase().startsWith(wantType || "~") && p.body) found = p.body; });
  return found ? { text: found, from: "body part" } : null;
}
// Reads the text/calendar part straight from the message as it arrived, for mail where Thunderbird does not hand the part over.
async function calFromRaw(id) {
  const raw = await T(messenger.messages.getRaw(id, { data_format: "BinaryString" }), 60000);
  const m = /(^|\n)content-type:[ \t]*text\/calendar[\s\S]*?\r?\n\r?\n/i.exec(raw); if (!m) return null;
  let h = m.index; { const b = raw.lastIndexOf("\n--", m.index); if (b > 0) h = b; }
  const head = raw.slice(h, m.index + m[0].length), at = m.index + m[0].length, end = raw.indexOf("\n--", at);
  let body = raw.slice(at, end < 0 ? undefined : end);
  if (/content-transfer-encoding:[ \t]*base64/i.test(head)) body = atob(body.replace(/[^A-Za-z0-9+/=]/g, ""));
  else if (/content-transfer-encoding:[ \t]*quoted-printable/i.test(head)) body = body.replace(/=\r?\n/g, "").replace(/=([0-9A-F]{2})/gi, (_, x) => String.fromCharCode(parseInt(x, 16)));
  return { text: new TextDecoder("utf-8").decode(Uint8Array.from(body, (c) => c.charCodeAt(0))), from: "raw message" };
}
