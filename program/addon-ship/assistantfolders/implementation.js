/* deskfolders.showAll(): every IMAP mailbox on a Microsoft host (outlook.office365.com and the like) is set to show all its folders, not only subscribed
   ones, and Thunderbird is asked once to find its folders, so they appear in the folder pane without a restart. Every other mailbox is left as it is. A
   mailbox already showing all folders is not touched. The first call also watches for mail servers Thunderbird loads or adds later, and does the same to
   them. assistant-ops.js calls it when the add-on starts, when an account is made, and with each list of mailboxes, which setup checks (decision 171:
   the Experiment "startup" event did nothing on Thunderbird 161, so nothing here waits for it). Microsoft is told by the host name; only when the host
   cannot be read is it told by the mailbox's folders, as the add-on's folder rule judged them: the account keys given (decision 195). Thunderbird 161's
   server has hostname, not hostName (its own MsgIncomingServer.sys.mjs: get hostname()); hostName is read only as a second try. Gives one line
   per IMAP mailbox: {account, server, host, microsoft, was (showing only subscribed folders before), now (as Thunderbird's setting reads back), changed,
   asked (Thunderbird was asked to find its folders; whether it has is not known here: the folders it lists show it), why}. Never an address: account and
   server keys and the host only.
   Everything is inside one function: all Experiment scripts share one global. */
this.deskfolders = (() => {
  const { ExtensionCommon } = ChromeUtils.importESModule("resource://gre/modules/ExtensionCommon.sys.mjs");
  const { MailServices } = ChromeUtils.importESModule("resource:///modules/MailServices.sys.mjs");
  const MICROSOFT = /(^|\.)(office365\.com|office365\.us|outlook\.com|office\.com|hotmail\.com|live\.com|outlook\.cn)$/i;
  let listener = null;

  // One server: its line, or null when it is not a Microsoft IMAP server. Showing only subscribed folders becomes all folders, then one discovery.
  // byFolders: account keys the folder rule says are Microsoft; used only when the host reads empty. The server listener has no account key, so there
  // the host alone decides; the next call with the keys catches the rest.
  function allFolders(server, account, byFolders) {
    if (!server || server.type !== "imap") return null;
    const host = String(server.hostname || server.hostName || "");
    const out = { account: account || null, server: String(server.key), host,
      microsoft: host ? MICROSOFT.test(host) : !!account && (byFolders || []).includes(account), was: null, now: null, changed: false, asked: false, why: "" };
    try {
      const imap = server.QueryInterface(Ci.nsIImapIncomingServer);
      out.was = !!imap.usingSubscription;
      if (out.was && out.microsoft) {
        imap.usingSubscription = false;
        out.changed = true;
        if (Services.io.offline) out.why = "Thunderbird is offline: it finds the folders at its next connection";
        else {
          try { server.performExpand(null); out.asked = true; }      // null: no window and no prompts
          catch (e) { out.why = "finding its folders waits for its next connection: " + String((e && e.name) || e); }
        }
      }
      out.now = !!imap.usingSubscription;
    } catch (e) {
      out.why = "could not change it: " + String((e && e.name) || e);
    }
    if (out.changed || out.why) console.log("assistant-folders: " + JSON.stringify(out));
    return out;
  }

  function showAll(byFolders) {
    if (!listener) {
      listener = { onServerLoaded: (server) => allFolders(server, null, []), onServerUnloaded() {}, onServerChanged() {} };
      MailServices.accounts.addIncomingServerListener(listener);
    }
    const lines = [];
    for (const account of MailServices.accounts.accounts) {
      const l = allFolders(account.incomingServer, String(account.key), Array.isArray(byFolders) ? byFolders.map(String) : []);
      if (l) lines.push(l);
    }
    return lines;
  }

  return class extends ExtensionCommon.ExtensionAPI {
    onShutdown() {
      if (listener) MailServices.accounts.removeIncomingServerListener(listener);
      listener = null;
    }

    getAPI() {
      return { deskfolders: { showAll: async (byFolders) => showAll(byFolders) } };
    }
  };
})();
