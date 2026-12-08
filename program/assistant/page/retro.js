// Retro look (decision 233): the section bar is a Windows 95 taskbar. A Start button opens a menu of the sections and Sign out;
// the clock sits at the right end. Built while the Retro look is on, taken away when another look is chosen.
(() => {
  let start = null, menu = null, tray = null, clock = 0;
  const nav = () => document.querySelector("nav[aria-label=Sections]");
  const root = () => document.querySelector(".page")?.closest("[data-look]");
  const time = () => new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  const tick = () => { tray.textContent = time(); tray.title = new Date().toLocaleDateString([], { weekday: "long", month: "long", day: "numeric", year: "numeric" }); };

  function close(focus) {
    if (!menu || menu.hidden) return;
    menu.hidden = true; start.setAttribute("aria-expanded", "false");
    if (focus) start.focus();
  }
  function open() {
    const items = menu.querySelector(".w95-items");
    items.replaceChildren();
    for (const b of nav().querySelectorAll(".btn[data-sec]")) {
      const it = document.createElement("button");
      it.type = "button"; it.setAttribute("role", "menuitem"); it.textContent = b.textContent;
      it.onclick = () => { close(false); b.click(); };
      items.append(it);
    }
    items.append(document.createElement("hr"));
    const out = document.createElement("button");
    out.type = "button"; out.setAttribute("role", "menuitem"); out.textContent = "Sign out...";
    out.onclick = () => { close(false); document.querySelector(".deskhead .btn.out")?.click(); };
    items.append(out);
    menu.hidden = false; start.setAttribute("aria-expanded", "true");
    items.querySelector("button").focus();
  }
  function build() {
    const n = nav(); if (!n || start) return;
    start = document.createElement("button");
    start.type = "button"; start.className = "btn w95-start"; start.textContent = "Start";
    start.setAttribute("aria-haspopup", "menu"); start.setAttribute("aria-expanded", "false");
    start.onclick = () => (menu.hidden ? open() : close(true));
    menu = document.createElement("div");
    menu.className = "w95-menu"; menu.hidden = true; menu.setAttribute("role", "menu"); menu.setAttribute("aria-label", "Start");
    menu.innerHTML = '<div class="w95-band" aria-hidden="true"><b>Your</b> assistant</div><div class="w95-items"></div>';
    menu.addEventListener("keydown", (e) => {
      const all = [...menu.querySelectorAll("button")], i = all.indexOf(document.activeElement);
      if (e.key === "Escape") { e.preventDefault(); close(true); }
      else if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); all[(i + (e.key === "ArrowDown" ? 1 : all.length - 1)) % all.length].focus(); }
    });
    tray = document.createElement("span");
    tray.className = "w95-tray"; tick();
    clock = setInterval(tick, 15000);
    n.prepend(start); n.append(tray); root().append(menu);
  }
  function tear() {
    if (!start) return;
    clearInterval(clock); start.remove(); menu.remove(); tray.remove(); start = menu = tray = null;
  }
  function follow() { const r = root(); if (r && r.dataset.look === "retro") build(); else tear(); }
  document.addEventListener("pointerdown", (e) => { if (menu && !menu.hidden && !menu.contains(e.target) && e.target !== start) close(false); }, true);
  new MutationObserver(() => requestAnimationFrame(follow)).observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["data-look"] });
  follow();
})();
