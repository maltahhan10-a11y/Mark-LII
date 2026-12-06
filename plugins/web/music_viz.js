// Music visualiser: the reactor's EQ ring shows the real spectrum, big beats
// send a wave out of the core. Python: JP.call("music_visualizer", "bands", [16]|null, level, beat).
JP.register("music_visualizer", (() => {
  "use strict";
  let lastAt = 0, on = false;
  const ring = ctx => ctx.R.parts.vringU;
  function off(ctx) { const u = ring(ctx); u.uBandsOn.value = 0; on = false; }
  return {
    enable() {},
    disable(ctx) { off(ctx); },
    bands(ctx, b, level, beat) {
      if (!b) return off(ctx);
      const u = ring(ctx);
      for (let i = 0; i < 16; i++) u.uB.value[i] = +b[i] || 0;
      u.uBandsOn.value = 1; on = true; lastAt = performance.now();
      if (ctx.page === "hub" && window.hub) window.hub.setLevel(Math.max(.15, level));     // the hub's level is ours while music plays
      if (beat) { const api = ctx.page === "hub" ? window.hub : window.orb; api && api.pulse && api.pulse(); }
    },
    frame(ctx) {
      if (on && performance.now() - lastAt > 800) off(ctx);                    // music stopped / helper gone
      return on;
    },
  };
})());
