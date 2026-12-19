import layout from "./data/zones.json";

/** Zone and hotspot layout, copied from backend/data/zones.json by scripts/sync_policies.py. */
export type Zone = { name: string; neighbours: string[] };
export type Hotspot = { name: string; zone: string };
export const ZONES = layout.zones as Record<string, Zone>;
export const HOTSPOTS = layout.hotspots as Record<string, Hotspot>;

export const placeName = (id: string | null | undefined) =>
  !id ? "unknown place" : ZONES[id]?.name ?? HOTSPOTS[id]?.name ?? id;
export const zoneOf = (id: string) => (ZONES[id] ? id : HOTSPOTS[id]?.zone ?? null);

/** Check-in choices: each zone, then its hotspots indented under it. */
export const PLACES = Object.entries(ZONES).flatMap(([zid, z]) => [
  { id: zid, label: z.name },
  ...Object.entries(HOTSPOTS).filter(([, h]) => h.zone === zid).map(([hid, h]) => ({ id: hid, label: `  ↳ ${h.name}` })),
]);
