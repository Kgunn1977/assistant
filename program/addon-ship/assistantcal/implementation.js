/* deskcal: one function, refreshMail, which has Thunderbird ask the server about the given mail folders.
   Everything is inside one function: all Experiment scripts share one global. */
this.deskcal = (() => {
const { ExtensionCommon } = ChromeUtils.importESModule("resource://gre/modules/ExtensionCommon.sys.mjs");
const DeskTimer = ChromeUtils.importESModule("resource://gre/modules/Timer.sys.mjs");
return class extends ExtensionCommon.ExtensionAPI {
  getAPI(context) {
    return { deskcal: {
      // Asks the server for news in the given IMAP folders of one account (headers only; nothing is changed). Returns counts and error codes, never names.
      async refreshMail(accountId, paths, timeoutMs) {
        const t0 = Date.now(), end = t0 + Math.min(timeoutMs, 300000);
        const out = { asked: 0, finished: 0, failed: 0, no_answer: 0, not_selectable: 0, not_found: 0, not_imap: 0, not_started: 0, error_codes: {} };
        const bad = (e) => { out.failed++; const k = String((e && e.name) || (typeof e === "number" ? "0x" + e.toString(16) : "Error")); out.error_codes[k] = (out.error_codes[k] || 0) + 1; };
        const one = (path) => {
          let f = null;
          try { f = context.extension.folderManager.get(accountId, path); } catch (e) { /* counted below */ }
          if (!f) { out.not_found++; return null; }
          if (!f.server || f.server.type !== "imap") { out.not_imap++; return null; }
          if (f.flags & Ci.nsMsgFolderFlags.ImapNoselect) { out.not_selectable++; return null; }
          out.asked++;
          return new Promise((resolve) => {
            let over = false;
            const finish = (how) => { if (over) return; over = true; DeskTimer.clearTimeout(timer); how(); resolve(); };
            const timer = DeskTimer.setTimeout(() => finish(() => { out.no_answer++; }), Math.max(1000, Math.min(60000, end - Date.now())));
            const listener = { QueryInterface: ChromeUtils.generateQI(["nsIUrlListener"]), OnStartRunningUrl() {},
              OnStopRunningUrl(url, code) { finish(() => { if (Components.isSuccessCode(code)) out.finished++; else bad(code); }); } };
            // updateFolder with an end signal. null = no window, no prompts (the first argument is a window or a yes/no, depending on the version)
            try { f.QueryInterface(Ci.nsIMsgImapMailFolder).updateFolderWithListener(null, listener); } catch (e) { finish(() => bad(e)); }
          });
        };
        const queue = paths.slice();
        const worker = async () => { while (queue.length && Date.now() < end) await one(queue.shift()); };
        await Promise.all([worker(), worker(), worker()]);
        out.not_started = queue.length; out.ms = Date.now() - t0;
        return out;
      },
    } };
  }
};
})();
