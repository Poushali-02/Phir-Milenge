import layout from "./data/zones.json";

/** Zone, hotspot, gate and desk layout, copied from backend/data/zones.json by scripts/sync_policies.py. */
export type LatLng = { lat: number; lng: number };
export type Zone = LatLng & { name: string; neighbours: string[]; exit: string; exit_walk_min: number; exit_hint: string };
export type Hotspot = LatLng & { name: string; zone: string };
export type Gate = LatLng & { name: string };
export type Desk = LatLng & { name: string; zone: string };
export const ZONES = layout.zones as Record<string, Zone>;
export const HOTSPOTS = layout.hotspots as Record<string, Hotspot>;
export const GATES = layout.gates as Record<string, Gate>;
export const DESKS = layout.desks as Record<string, Desk>;

export const placeName = (id: string | null | undefined) =>
  !id ? "unknown place" : ZONES[id]?.name ?? HOTSPOTS[id]?.name ?? id;
export const zoneOf = (id: string) => (ZONES[id] ? id : HOTSPOTS[id]?.zone ?? null);
export const position = (id: string): LatLng | null => ZONES[id] ?? HOTSPOTS[id] ?? GATES[id] ?? DESKS[id] ?? null;

/** Check-in choices: each zone, then its hotspots indented under it. */
export const PLACES = Object.entries(ZONES).flatMap(([zid, z]) => [
  { id: zid, label: z.name },
  ...Object.entries(HOTSPOTS).filter(([, h]) => h.zone === zid).map(([hid, h]) => ({ id: hid, label: `  ↳ ${h.name}` })),
]);

export function distanceM(a: LatLng, b: LatLng): number {
  const r = 6371000, rad = Math.PI / 180;
  const dp = (b.lat - a.lat) * rad, dl = (b.lng - a.lng) * rad;
  const h = Math.sin(dp / 2) ** 2 + Math.cos(a.lat * rad) * Math.cos(b.lat * rad) * Math.sin(dl / 2) ** 2;
  return 2 * r * Math.asin(Math.sqrt(h));
}

/** Nearest tower to a point. Runs on the phone: the position is never sent anywhere. */
export function nearestZone(p: LatLng): { zone: string; metres: number } {
  return Object.entries(ZONES).map(([zone, z]) => ({ zone, metres: distanceM(p, z) })).sort((a, b) => a.metres - b.metres)[0];
}
