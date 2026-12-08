// Greenscreen burn-in: once the screen has sat still for 5 seconds, the next change to it (a scroll, new or switched content, typing, a resize)
// leaves the old screen faintly on the glass, fading over a second. Greenscreen only; off when the computer asks for reduced motion. Styles: looks.css.
"use strict";
(function () {
  const STILL = 5000, FADE = 1000;
  const root = document.querySelector(".page")?.closest("[data-look]");
  if (!root) return;
  let kept = null, timer = null;
  const on = () => root.dataset.look === "greenscreen" && !matchMedia("(prefers-reduced-motion: reduce)").matches;
  const wait = () => { clearTimeout(timer); timer = setTimeout(keep, STILL); };
  function keep() {                         // a copy of the screen as it stands, not yet shown
    if (!on()) return wait();
    const box = document.createElement("div");
    box.className = "crt-ghost"; box.setAttribute("aria-hidden", "true"); box.inert = true;
    const copy = root.cloneNode(true);
    copy.style.top = -scrollY + "px"; copy.style.width = root.offsetWidth + "px";
    const fields = copy.querySelectorAll("input,textarea,select");
    root.querySelectorAll("input,textarea,select").forEach((f, i) => {
      const c = fields[i]; if (!c) return;
      if (f.type === "checkbox" || f.type === "radio") c.checked = f.checked; else c.value = f.value;
    });
    box.append(copy); kept = box;
  }
  function changed() {                      // the screen changed: show the kept copy and let it fade
    if (kept) {
      const g = kept; kept = null;
      document.body.append(g);
      g.classList.add("on"); void g.offsetWidth; g.classList.add("fade");
      setTimeout(() => g.remove(), FADE + 60);
    }
    wait();
  }
  for (const ev of ["scroll", "resize", "input", "change"]) addEventListener(ev, changed, { passive: true, capture: true });
  new MutationObserver(changed).observe(root, { childList: true, subtree: true, characterData: true, attributes: true });
  wait();
})();
