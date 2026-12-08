// Broadsheet layout and motion.
// Columns: cards sit in two newspaper columns, each card placed in sort order into whichever column is shorter,
// so the columns run at their own heights and the order still reads roughly top to bottom. An open card spans both columns.
// Page turns: moving to a section further along the section bar turns the page open, moving back turns it closed (.root data-turn);
// each turn scrolls so the section bar sits at the very top of the window, and a jump of several sections flips through the pages between.
// Cards: each open and each close turns the card over into its new frame.
// Broadsheet only. Styles: looks.css (.feed.bs-cols, .bs-oldpage, bs-leaf, bs-back).
"use strict";
(function () {
  const host = () => document.querySelector("div#deskcards");
  const on = () => host()?.dataset.look === "broadsheet";
  const open = c => c.querySelector(":scope>.chead")?.getAttribute("aria-expanded") === "true";
  function fit(c) {                         // a card spans as many 1-pixel rows as it is tall; an open card keeps the row it stood at
    if (!on()) { c.style.gridRow = ""; return; }
    const h = "span " + Math.max(1, Math.ceil(c.offsetHeight + 1));
    if (!open(c)) { c.dataset.row = c.offsetTop - c.parentElement.offsetTop - c.parentElement.clientTop - parseFloat(getComputedStyle(c.parentElement).paddingTop) + 1; c.style.gridRow = "auto / " + h; }
    else c.style.gridRow = (c === c.parentElement.firstElementChild ? "auto" : c.dataset.row || "auto") + " / " + h;
  }
  const sizes = new ResizeObserver(es => es.forEach(e => fit(e.target)));
  let queued = false;
  function all() {
    queued = false;
    const feed = host()?.querySelector("#feed");
    if (!feed) return;
    feed.classList.toggle("bs-cols", on());
    feed.querySelectorAll(":scope>.hcard:not(.bs-flipcopy)").forEach(c => { sizes.observe(c); fit(c); });
  }
  const soon = () => { if (!queued) { queued = true; requestAnimationFrame(all); } };
  // Page turns. A copy of each page is kept as it was when last left; a jump of several sections flips quickly through
  // the copies of the pages in between. Every page is copied out of sight once the site has loaded, and again each time it is left.
  // The live page turns last.
  const STEP = 0.12, QUICK = 0.45;
  const pages = () => [...document.querySelectorAll(".page>.cardcols,.secmain:not(.bs-unseen)>section.sec")];
  const tabs = () => [...document.querySelectorAll("nav[aria-label=Sections] .btn")];
  const still = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
  const kept = new Map();                   // section name -> { copy, as, left, width }
  let was = -1, wasName = "";
  function snap(name) {                     // keep a copy of the page showing now, under its section's name
    const live = pages().find(p => p.getClientRects().length);
    if (!live || !name) return;
    const at = live.offsetParent ? live.offsetParent.getBoundingClientRect().left : 0;   // offsets ignore a turn's slant
    kept.set(name, { copy: still_(live), as: getComputedStyle(live).display, left: at + live.offsetLeft, width: live.offsetWidth });
  }
  function still_(el) {                     // a copy that runs nothing: frames (an add-on's page, an email's body) become blank boxes
    const c = el.cloneNode(true), real = el.querySelectorAll("iframe");
    c.querySelectorAll("iframe").forEach((f, i) => {
      const r = real[i], b = document.createElement("div");
      b.className = f.className; b.style.cssText = f.style.cssText;
      if (r) { b.style.width = r.offsetWidth + "px"; b.style.height = r.offsetHeight + "px"; }
      f.replaceWith(b);
    });
    return c;
  }
  async function every() {                  // after the page has loaded: draw each other section out of sight once and keep its copy
    const root = document.querySelector(".page")?.closest("[data-look]"), main = document.querySelector(".page>.secmain");
    if (!root || !main || typeof D === "undefined" || !D.sections || !D.el) return;
    const at = main.offsetParent ? main.offsetParent.getBoundingClientRect().left : 0, left = at + main.offsetLeft, width = main.offsetWidth;
    kept.has("cards") || kept.set("cards", { copy: still_(D.el.cards), as: "", left, width });
    for (const b of tabs()) {
      const name = b.dataset.sec, s = D.sections[name];
      if (!s || !s.show || name === "cards" || name === D.section || kept.has(name)) continue;
      const box = document.createElement("div");
      box.className = "col secmain bs-unseen"; box.inert = true; box.setAttribute("aria-hidden", "true");
      Object.assign(box.style, { position: "absolute", left: "-100000px", top: "0", width: width + "px", gap: "20px" });
      main.after(box);
      try { await s.show(box); } catch (e) { /* a section that cannot draw out of sight is copied when it is first opened */ }
      await new Promise(r => setTimeout(r, 1200));      // what each section reads in after it draws
      const page = box.querySelector(":scope>section.sec") || box.firstElementChild;
      if (page && !kept.has(name)) kept.set(name, { copy: still_(page), as: "", left, width });
      box.remove();
    }
  }
  addEventListener("load", () => setTimeout(() => (window.requestIdleCallback || setTimeout)(every), 3000));
  document.addEventListener("click", e => { if (e.target.closest?.("nav[aria-label=Sections] .btn")) snap(wasName); }, true);   // before the page changes
  function sheet(root, name, z, bar) {      // a still copy of a kept page, laid over the page area
    const k = kept.get(name);
    if (!k) return null;
    const box = document.createElement("div");
    box.className = "bs-oldpage"; box.inert = true; box.setAttribute("aria-hidden", "true");
    Object.assign(box.style, { left: k.left + "px", top: bar + "px", width: k.width + "px", height: innerHeight - bar + "px", zIndex: z });
    const copy = k.copy.cloneNode(true);
    copy.removeAttribute("hidden"); copy.style.display = k.as; copy.style.animation = "none";
    // ids stay so the copy keeps its look; it sits last on the page, so lookups by id still find the real page first
    box.append(copy);
    root.append(box);
    return box;
  }
  function turn() {                         // runs before the new section is drawn, so its turn plays the right way
    const root = document.querySelector(".page")?.closest("[data-look]"), all = tabs();
    const now = all.findIndex(b => b.classList.contains("on"));
    if (!root || now < 0 || now === was) return;
    const names = all.map(b => b.dataset.sec);
    root.dataset.turn = now < was ? "close" : "open";
    if (was >= 0 && root.dataset.look === "broadsheet") {
      top(root);
      if (!still()) (now > was ? up : down)(root, names, was, now);
    }
    was = now; wasName = names[now];
    requestAnimationFrame(() => kept.has(wasName) || snap(wasName));
  }
  function up(root, names, from, to) {      // the page left, then each page between, lift on the left edge and turn away in turn
    const bar = root.querySelector(".deskbar").getBoundingClientRect().bottom;
    const run = names.slice(from, to).filter(n => kept.has(n)), quick = run.length > 1;
    run.forEach((n, i) => {
      const box = sheet(root, n, 40 + run.length - i, bar);
      if (quick) { box.style.animationDuration = QUICK + "s"; box.style.animationDelay = i * STEP + "s"; }
      box.addEventListener("animationend", () => box.remove(), { once: true });
    });
  }
  function down(root, names, from, to) {    // each page between swings back over from the left in turn, then the live page lands on top
    const bar = root.querySelector(".deskbar").getBoundingClientRect().bottom;
    const run = names.slice(to + 1, from).reverse().filter(n => kept.has(n));
    if (!run.length) return;
    const boxes = run.map((n, i) => {
      const box = sheet(root, n, 40 + i, bar);
      Object.assign(box.style, { animation: `bs-back ${QUICK}s cubic-bezier(.2,.7,.3,1) ${i * STEP}s both`, transformOrigin: "0 50%" });
      return box;
    });
    requestAnimationFrame(() => {
      const live = pages().find(p => p.getClientRects().length);
      if (!live) return boxes.forEach(b => b.remove());
      Object.assign(live.style, { position: "relative", zIndex: 41 + run.length, animationDelay: run.length * STEP + "s", animationFillMode: "backwards" });
      const done = () => { boxes.forEach(b => b.remove()); Object.assign(live.style, { position: "", zIndex: "", animationDelay: "", animationFillMode: "" }); };
      live.addEventListener("animationend", done, { once: true });
      setTimeout(done, (run.length * STEP + 1) * 1000);
    });
  }
  function top(root) {                     // the new page starts with the section bar at the very top of the window
    const bar = root.querySelector(".deskbar");
    if (!bar) return;
    bar.style.position = "static";
    const y = bar.getBoundingClientRect().top + scrollY;
    bar.style.position = "";
    scrollTo({ top: y, behavior: "instant" });
  }
  new MutationObserver(turn).observe(document.body, { subtree: true, attributes: true, attributeFilter: ["class"] });
  turn();
  // Cards turn over into their new frame: the card as it stood turns edge-on while moving halfway to where it will be,
  // then the card as it is now turns the rest of the way into place; the cards around it slide to their new places meanwhile.
  const HALF = 210;
  let before = null;                        // the card about to change, as it stood: its box and a still copy
  function catchCard(e) {
    if (e.type === "keydown" && e.key !== "Enter" && e.key !== " ") return;
    const head = e.target.closest?.("#feed>.hcard>.chead"), card = head?.parentElement;
    if (!card || !on() || still()) return;
    const others = [...card.parentElement.querySelectorAll(":scope>.hcard:not(.bs-flipcopy)")].filter(c => c !== card).map(c => [c, c.getBoundingClientRect()]);
    before = { card, box: card.getBoundingClientRect(), copy: still_(card), others };
  }
  document.addEventListener("click", catchCard, true);
  document.addEventListener("keydown", catchCard, true);
  function flip(list) {
    const m = list.find(m => m.attributeName === "aria-expanded" && m.target.matches(".chead") && before && m.target.parentElement === before.card);
    if (!m) return;
    const { card, box: a, copy, others } = before; before = null;
    card.style.visibility = "hidden";
    copy.classList.add("bs-flipcopy"); copy.inert = true; copy.setAttribute("aria-hidden", "true");
    Object.assign(copy.style, { position: "fixed", left: a.left + "px", top: a.top + "px", width: a.width + "px", height: a.height + "px", margin: "0", zIndex: 30, gridRow: "" });
    card.parentElement.append(copy);
    {                                       // the new frame: the columns are settled now, before anything is drawn
      card.parentElement.querySelectorAll(":scope>.hcard:not(.bs-flipcopy)").forEach(fit);
      const b = card.getBoundingClientRect();
      const mid = { x: (a.left + b.left + (a.width + b.width) / 2) / 2, y: (a.top + b.top + (a.height + b.height) / 2) / 2, w: (a.width + b.width) / 2, h: (a.height + b.height) / 2 };
      const toward = (r, deg) => `translate(${mid.x - (r.left + r.width / 2)}px,${mid.y - (r.top + r.height / 2)}px) scale(${mid.w / r.width},${mid.h / r.height}) perspective(1400px) rotateY(${deg}deg)`;
      const ease = { duration: HALF, easing: "cubic-bezier(.4,0,1,1)" };
      copy.animate([{ transform: "none" }, { transform: toward(a, 90) }], { ...ease, fill: "forwards" }).finished.then(() => copy.remove());
      card.style.visibility = "";
      card.animate([{ transform: toward(b, -90) }, { transform: "none" }], { duration: HALF, delay: HALF, easing: "cubic-bezier(0,0,.6,1)", fill: "backwards" });
      for (const [c, was] of others) {      // the cards around it slide to their new places while it turns
        const now = c.getBoundingClientRect(), dx = was.left - now.left, dy = was.top - now.top;
        if (Math.abs(dx) + Math.abs(dy) > 1) c.animate([{ transform: `translate(${dx}px,${dy}px)` }, { transform: "none" }], { duration: 2 * HALF, easing: "cubic-bezier(.3,0,.3,1)" });
      }
    }
  }
  new MutationObserver(flip).observe(document.body, { subtree: true, attributes: true, attributeFilter: ["aria-expanded"] });
  new MutationObserver(soon).observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["data-look", "aria-expanded"] });
  soon();
})();
