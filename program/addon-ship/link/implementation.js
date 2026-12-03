// Read-only: for each message id, is the whole message already on this computer? 1 yes, 0 no (reading it needs the server), -1 not known. Nothing else leaves here.
var { ExtensionCommon } = ChromeUtils.importESModule("resource://gre/modules/ExtensionCommon.sys.mjs");
this.desklink = class extends ExtensionCommon.ExtensionAPI {
  getAPI(context) {
    return { desklink: {
      async offline(ids) {
        return ids.map((id) => {
          try {
            const h = context.extension.messageManager.get(id);
            if (!h || !h.folder) return -1;
            if (h.folder.server && h.folder.server.type !== "imap") return 1;
            return h.folder.hasMsgOffline(h.messageKey) ? 1 : 0;
          } catch (e) { return -1; }
        });
      },
    } };
  }
};
