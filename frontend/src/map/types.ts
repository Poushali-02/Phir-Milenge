export type GateStatus = "open" | "crowded" | "closed";

/** What to draw on top of the layout. Every field is optional. */
export type MapLayers = {
  counts?: Record<string, number>;          // volunteers checked in, per zone / hotspot id
  searching?: Record<string, number>;       // open searches per zone ("ALL" = every zone)
  gates?: Record<string, GateStatus>;
  me?: string | null;                       // my check-in place
  highlightZone?: string | null;            // exit page: "you are here"
  highlightGate?: string | null;            // exit page: "go here"
  route?: [number, number][] | null;        // walking route to draw, [lng, lat] points
  checkpoints?: Record<string, "open" | "blocked">;
  showHotspots?: boolean;
  showDesks?: boolean;
};

export const GATE_COLOR: Record<GateStatus, string> = { open: "#1d7a46", crowded: "#b26b00", closed: "#b3261e" };
