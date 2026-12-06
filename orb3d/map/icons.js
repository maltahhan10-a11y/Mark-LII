// Line icons for the map (24-unit grid, stroked with currentColor) -- no emoji.
window.MapIcons = (function () {
  "use strict";
  const P = {
    search: '<circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/>',
    locate: '<circle cx="12" cy="12" r="7.5"/><path d="M12 2v3.5M12 18.5V22M2 12h3.5M18.5 12H22"/><circle cx="12" cy="12" r="2.4" fill="currentColor"/>',
    expand: '<path d="M8 3H5a2 2 0 0 0-2 2v3M21 8V5a2 2 0 0 0-2-2h-3M3 16v3a2 2 0 0 0 2 2h3M16 21h3a2 2 0 0 0 2-2v-3"/>',
    home: '<path d="M3 10.5L12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6h-6v6H4a1 1 0 0 1-1-1z"/>',
    work: '<rect x="3" y="7" width="18" height="13" rx="2"/><path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2M3 13h18"/>',
    cap: '<path d="M2 9l10-5 10 5-10 5z"/><path d="M6 11v5c3 2.5 9 2.5 12 0v-5M22 9v5"/>',
    star: '<path d="M12 3l2.8 5.7 6.2.9-4.5 4.4 1.1 6.2L12 17.3l-5.6 2.9 1.1-6.2L3 9.6l6.2-.9z"/>',
    pin: '<path d="M12 21s-7-6.2-7-11.5a7 7 0 0 1 14 0C19 14.8 12 21 12 21z"/><circle cx="12" cy="9.5" r="2.5"/>',
    car: '<path d="M5 17h14M4 17v-5l2.2-5.2A2 2 0 0 1 8 5.5h8a2 2 0 0 1 1.8 1.3L20 12v5M4 12h16"/><circle cx="7.5" cy="17.5" r="1.8"/><circle cx="16.5" cy="17.5" r="1.8"/>',
    bike: '<circle cx="5.5" cy="16.5" r="3.5"/><circle cx="18.5" cy="16.5" r="3.5"/><path d="M5.5 16.5L9 9h6l3.5 7.5M9 9l3 7.5L15 9M7.5 6h3"/>',
    foot: '<circle cx="13" cy="4" r="2"/><path d="M10 21l2-6 3 3v3M12 15l-1-5 4 1 2 3M11 10l-3 2-1 3"/>',
    plane: '<path d="M21 15.5v-2l-8-5V3.5a1.5 1.5 0 0 0-3 0v5l-8 5v2l8-2.5V18l-2 1.5V21l3.5-1 3.5 1v-1.5L13 18v-5z"/>',
    coffee: '<path d="M4 9h13v5a5 5 0 0 1-5 5H9a5 5 0 0 1-5-5z"/><path d="M17 10h1.5a2.5 2.5 0 0 1 0 5H17M8 3v3M12 3v3"/>',
    food: '<path d="M7 3v8M5 3v5a2 2 0 0 0 4 0V3M7 11v10M17 21V3c-2 1.5-3 4-3 7v4h3"/>',
    fuel: '<path d="M4 21V5a2 2 0 0 1 2-2h6a2 2 0 0 1 2 2v16M3 21h12M4 10h10"/><path d="M14 8l3 2v8a1.5 1.5 0 0 0 3 0V8l-3-3"/>',
    plus: '<rect x="3.5" y="3.5" width="17" height="17" rx="4"/><path d="M12 8v8M8 12h8"/>',
    cart: '<path d="M3 4h2l2.4 11h10.2L20 7H6.2"/><circle cx="9" cy="19.5" r="1.5"/><circle cx="17" cy="19.5" r="1.5"/>',
    card: '<rect x="2.5" y="5" width="19" height="14" rx="2"/><path d="M2.5 10h19M6 15h4"/>',
    tree: '<path d="M12 22v-5M12 2l6 9h-3l4 6H5l4-6H6z"/>',
    gym: '<path d="M6.5 6.5v11M17.5 6.5v11M3 9.5v5M21 9.5v5M6.5 12h11"/>',
    bed: '<path d="M3 18V6M3 14h18v4M21 14v-3a3 3 0 0 0-3-3h-7v6"/><circle cx="7" cy="11" r="2"/>',
    bag: '<path d="M5 8h14l-1 13H6z"/><path d="M9 8V6a3 3 0 0 1 6 0v2"/>',
    bus: '<rect x="5" y="3" width="14" height="15" rx="3"/><path d="M5 11h14M8 21l1.5-3M16 21l-1.5-3"/>',
    city: '<path d="M3 21h18M5 21V8l5-3v16M10 21V10h9v11M13 13h3M13 17h3"/>',
    swap: '<path d="M7 4v16M7 4L4 7M7 4l3 3M17 20V4M17 20l-3-3M17 20l3-3"/>',
    close: '<path d="M6 6l12 12M18 6L6 18"/>',
    spark: '<path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z"/><path d="M19 15l.7 1.8 1.8.7-1.8.7L19 20l-.7-1.8-1.8-.7 1.8-.7z"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
    moon: '<path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"/>',
    cube: '<path d="M12 2l9 5v10l-9 5-9-5V7z"/><path d="M3 7l9 5 9-5M12 12v10"/>',
    route: '<circle cx="6" cy="19" r="2.5"/><circle cx="18" cy="5" r="2.5"/><path d="M8.5 19H16a3.5 3.5 0 0 0 0-7H8a3.5 3.5 0 0 1 0-7h7.5"/>',
    send: '<path d="M5 12h14M13 6l6 6-6 6"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    left: '<path d="M9 14L4 9l5-5"/><path d="M4 9h10a6 6 0 0 1 6 6v5"/>',
    right: '<path d="M15 14l5-5-5-5"/><path d="M20 9H10a6 6 0 0 0-6 6v5"/>',
    sleft: '<path d="M5 10V4h6M5 4l7 7v9"/>',
    sright: '<path d="M19 10V4h-6M19 4l-7 7v9"/>',
    straight: '<path d="M12 20V4M6 10l6-6 6 6"/>',
    uturn: '<path d="M15 20V9a5 5 0 0 0-10 0v3M2 9l3 3 3-3"/>',
    round: '<path d="M12 21v-6"/><circle cx="12" cy="10" r="4.5"/><path d="M15.5 6.5L19 3M15 3h4v4"/>',
    flag: '<path d="M5 21V4M5 4h11l-2 4 2 4H5"/>',
  };
  const svg = (name, size) => `<svg class="ic" viewBox="0 0 24 24" width="${size || 18}" height="${size || 18}" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">${P[name] || P.pin}</svg>`;
  // What a place is -> [icon, colour]: the colour language of the pins and chips.
  const KINDS = [[/cafe|coffee/, "coffee", "#b07a52"], [/restaurant|food|fast_food|pizza|burger|bistro|diner/, "food", "#ff6d3a"],
    [/supermarket|grocer|convenience|bakery/, "cart", "#14b8a6"], [/fuel|gas/, "fuel", "#3b82f6"],
    [/pharmacy|hospital|clinic|doctor|dentist/, "plus", "#ef4444"], [/park|garden|playground|nature/, "tree", "#22c55e"],
    [/atm|bank/, "card", "#8b5cf6"], [/gym|fitness|sport/, "gym", "#d946ef"], [/hotel|motel|hostel|guest/, "bed", "#ec4899"],
    [/mall|shop|store|department|retail/, "bag", "#f59e0b"], [/school|universit|college|kindergarten/, "cap", "#6366f1"],
    [/airport|aerodrome/, "plane", "#0ea5e9"], [/station|bus|train|metro|tram/, "bus", "#64748b"],
    [/city|town|village|suburb|neighbourhood|quarter|district/, "city", "#94a3b8"]];
  function kind(k) { k = String(k || "").toLowerCase(); for (const [re, ic, c] of KINDS) if (re.test(k)) return [ic, c]; return ["pin", "#5b8cff"]; }
  // A turn instruction -> its arrow.
  function turn(t) {
    return /arrive/i.test(t) ? "flag" : /fly|air/i.test(t) ? "plane" : /roundabout|rotary/i.test(t) ? "round" : /u-turn/i.test(t) ? "uturn"
      : /left/i.test(t) ? (/slight|bear|keep/i.test(t) ? "sleft" : "left") : /right/i.test(t) ? (/slight|bear|keep/i.test(t) ? "sright" : "right") : "straight";
  }
  return {svg, kind, turn, has: n => n in P};
})();
