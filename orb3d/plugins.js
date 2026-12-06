// Plugin modules for the orb and hub pages.
//
// Python (core/plugin_host.py) injects each enabled plugin's page script on
// load; the script calls JP.register(name, {enable, disable, frame, ...}).
// The page calls JP.init(ctx) once its scene exists and JP.frame() every
// frame; frame() returning true keeps the page at full frame rate. A module
// that throws in frame() is switched off rather than breaking the page.
window.JP = (() => {
  "use strict";
  const mods = {}, want = {}, live = {};
  let ctx = null;
  const guard = (name, fn) => { try { return fn(); } catch (e) { console.error("[plugin " + name + "]", e); } };
  function sync(name) {
    const m = mods[name];
    if (!m || !ctx) return;
    const on = !!want[name];
    if (on && !live[name]) { live[name] = true; m.enable && guard(name, () => m.enable(ctx)); }
    else if (!on && live[name]) { live[name] = false; m.disable && guard(name, () => m.disable(ctx)); }
  }
  return {
    init(c) { ctx = c; Object.keys(mods).forEach(sync); },
    register(name, mod) {
      if (mods[name] && live[name] && mods[name].disable) guard(name, () => mods[name].disable(ctx));
      mods[name] = mod; live[name] = false; sync(name);
    },
    setEnabled(name, on) { want[name] = !!on; sync(name); },
    on(name) { return !!live[name]; },
    call(name, fn, ...args) { const m = mods[name]; if (m && live[name] && typeof m[fn] === "function") return guard(name, () => m[fn](ctx, ...args)); },
    frame(t, dt, s) {
      let busy = false;
      for (const n in mods) {
        const m = mods[n];
        if (!live[n] || !m.frame) continue;
        try { if (m.frame(ctx, t, dt, s)) busy = true; }
        catch (e) { console.error("[plugin " + n + "] frame", e); live[n] = false; m.disable && guard(n, () => m.disable(ctx)); }
      }
      return busy;
    },
  };
})();
