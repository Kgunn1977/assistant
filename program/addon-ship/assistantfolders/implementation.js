/* deskfolders: no functions. When the add-on starts, and whenever Thunderbird loads or adds a mail server, every IMAP mailbox on a Microsoft host
   (outlook.office365.com and the like) is set to show all its folders, not only subscribed ones, and Thunderbird is asked once to find its folders,
   so they appear in the folder pane without a restart. Every other mailbox is left as it is. A mailbox already showing all folders is not touched.
   Nothing of the assistant's own folder lists changes here. The log names the server's key and host, never an address.
   Everything is inside one function: all Experiment scripts share one global. */
this.deskfolders = (() => {
  const { ExtensionCommon } = ChromeUtils.importESModule("resource://gre/modules/ExtensionCommon.sys.mjs");
  const { MailServices } = ChromeUtils.importESModule("resource:///modules/MailServices.sys.mjs");
  const MICROSOFT = /(^|\.)(office365\.com|office365\.us|outlook\.com|office\.com|hotmail\.com|live\.com|outlook\.cn)$/i;

  // One server: true when it was changed. A Microsoft IMAP server showing only subscribed folders gets all folders and one folder discovery.
  function allFolders(server) {
    try {
      if (!server || server.type !== "imap" || !MICROSOFT.test(String(server.hostName || ""))) return false;
      const imap = server.QueryInterface(Ci.nsIImapIncomingServer);
      if (!imap.usingSubscription) return false;
      imap.usingSubscription = false;
      try { server.performExpand(null); }                    // null: no window and no prompts (a window or a yes/no, depending on the version)
      catch (e) { console.log("assistant-folders: " + server.key + " (" + server.hostName + ") shows all folders; finding them waits for its next connection: " + String((e && e.name) || e)); return true; }
      console.log("assistant-folders: " + server.key + " (" + server.hostName + ") shows all folders now (it showed only subscribed ones); Thunderbird is finding them");
      return true;
    } catch (e) {
      console.log("assistant-folders: could not change " + String(server && server.key) + ": " + String((e && e.name) || e));
      return false;
    }
  }

  return class extends ExtensionCommon.ExtensionAPI {
    onStartup() {
      for (const account of MailServices.accounts.accounts) allFolders(account.incomingServer);
      this.listener = { onServerLoaded: (server) => allFolders(server), onServerUnloaded() {}, onServerChanged() {} };
      MailServices.accounts.addIncomingServerListener(this.listener);
    }

    onShutdown() {
      if (this.listener) MailServices.accounts.removeIncomingServerListener(this.listener);
      this.listener = null;
    }

    getAPI() {
      return { deskfolders: {} };
    }
  };
})();
