// Lecture capture: a REC badge on the orb while a lecture is recording.
JP.register("lecture", (() => {
  "use strict";
  let el = null, since = 0, tick = null;
  function render() {
    if (!el) return;
    const s = Math.max(0, Math.floor((Date.now() - since) / 1000));
    el.lastChild.textContent = `REC ${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  }
  function hideIt() { clearInterval(tick); tick = null; el && el.remove(); el = null; }
  return {
    enable() {},
    disable() { hideIt(); },
    show(ctx, on, startMs) {
      if (!on) return hideIt();
      since = startMs || Date.now();
      if (!el) {
        el = document.createElement("div");
        el.style.cssText = "position:fixed;top:6px;right:6px;display:flex;align-items:center;gap:5px;padding:3px 8px 3px 6px;" +
          "border-radius:999px;background:rgba(30,0,6,.72);border:1px solid rgba(255,60,90,.7);color:#ffd6de;" +
          "font:700 9px Rajdhani,sans-serif;letter-spacing:.14em;pointer-events:none;box-shadow:0 0 12px rgba(255,40,80,.45)";
        const dot = document.createElement("i");
        dot.style.cssText = "width:7px;height:7px;border-radius:50%;background:#ff2d55;box-shadow:0 0 8px #ff2d55;animation:recb 1.2s ease-in-out infinite";
        const st = document.createElement("style"); st.textContent = "@keyframes recb{50%{opacity:.25}}"; el.appendChild(st);
        el.appendChild(dot); el.appendChild(document.createElement("span"));
        document.body.appendChild(el);
      }
      render(); clearInterval(tick); tick = setInterval(render, 1000);
    },
  };
})());
