// The twelve layers, back to front. Version 5 of the Helix Core spec (18 Dec 2026).
// name, depth when whole, how far it travels, order of leaving, number, title, what the label says
//
// The stack peels from both ends at once: the HUD and the cradle go first and the core last. Going strictly
// front to back, as the spec's list has it, would push the turbine through the base plate on the way.
export const LAYERS = [
  ['cradle', -.74, -2.30, 0, '01', 'Maglev cradle', 'Circuit board, 4 copper lift coils, hall sensors, light ring'],
  ['base', -.48, -1.75, 1, '02', 'Heat-sink base plate', '72 fins, 36 vent slots, 24 notches, 6 hub bolts'],
  ['turbine', -.38, -1.38, 2, '03', 'Turbine rotor', '40 heat-tinted blades, 24 bolts, light dashes on the tips'],
  ['stator', -.31, -1.08, 3, '04', 'Stator vane ring', '28 vanes leaning the other way, nearly still'],
  ['gears', -.235, -.72, 4, '05', 'Planetary gear stage', 'Sun 24T, six 12T planets on rubies, ring 48T'],
  ['balance', -.16, -.36, 5, '06', 'Balance regulator', 'Brass wheel, timing screws, 11-turn blue hairspring'],
  ['core', -.12, .08, 5, '07', 'Core, gimbals and collar', 'White-hot core, 3 gimbals, 24-segment light collar'],
  ['lens', 0, .32, 4, '08', 'Core lens and retainer', '4 stepped light rings, 24-hole retainer, 5 spokes'],
  ['cells', .05, .60, 3, '09', 'Reactor cell ring', '18 swept glass cells, wound wire, steel frame'],
  ['iris', .13, 1.02, 2, '10', 'Iris shutter', '9 blades: opens on wake, closes on error'],
  ['bezel', .07, 1.42, 1, '11', 'Crown bezel and armour', '12 plates, 12 light slits, 6 clamps, engraved ring'],
  ['hud', .56, 1.85, 0, '12', 'Holographic HUD', 'Turning telemetry and a voice meter'],
];
export const LAST = 5;                                              // the highest order of leaving
export const CELLS = 18, SWEEP = .74, CANT = .30, CELL_R = .66, GROW = 1.32;      // the cell ring, already at its full size
