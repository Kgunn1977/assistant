// Shows the phone alerts the desk sends, and opens the desk when one is pressed. It keeps nothing and answers no page requests.
"use strict";
self.addEventListener("push", (e) => {
  let m = {};
  try { m = e.data ? e.data.json() : {}; } catch (err) { m = { line: e.data.text() }; }
  e.waitUntil(self.registration.showNotification(m.title || "Your assistant", { body: m.line || m.body || "", data: { card: m.card == null ? null : m.card } }));
});
self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const card = e.notification.data && e.notification.data.card, to = "/#cards" + (card == null ? "" : "/" + encodeURIComponent(card));
  e.waitUntil(self.clients.matchAll({ type: "window" }).then((all) => (all.length ? all[0].navigate(to).then((c) => (c || all[0]).focus()) : self.clients.openWindow(to))));
});
