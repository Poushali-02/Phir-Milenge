import { DESKS, GATES, HOTSPOTS, ZONES, type LatLng } from "../zones";
import { GATE_COLOR, type MapLayers } from "./types";

const W = 360, PAD = 34, MAX_H = 420;

/** A schematic map drawn from zones.json: no tiles, works offline, costs nothing. */
export function DrawnMap({ layers }: { layers: MapLayers }) {
  const pts: LatLng[] = [...Object.values(ZONES), ...Object.values(HOTSPOTS), ...Object.values(GATES), ...Object.values(DESKS)];
  const lats = pts.map((p) => p.lat), lngs = pts.map((p) => p.lng);
  const [minLat, maxLat, minLng, maxLng] = [Math.min(...lats), Math.max(...lats), Math.min(...lngs), Math.max(...lngs)];
  // Keep the aspect ratio (1 degree of longitude is shorter than 1 of latitude here).
  const kx = Math.cos(((minLat + maxLat) / 2) * Math.PI / 180);
  const s = Math.min((W - 2 * PAD) / ((maxLng - minLng) * kx || 1), (MAX_H - 2 * PAD - 40) / ((maxLat - minLat) || 1));
  const H = Math.round(2 * PAD + (maxLat - minLat) * s + 44);   // content + a strip of sea
  const xy = (p: LatLng): [number, number] => [PAD + (p.lng - minLng) * kx * s, PAD + (maxLat - p.lat) * s];
  const seaY = xy({ lat: minLat, lng: minLng })[1] + 16;
  const searching = layers.searching ?? {};
  const everywhere = (searching.ALL ?? 0) > 0;
  const count = (id: string) => layers.counts?.[id];

  const route = layers.highlightZone && layers.highlightGate && ZONES[layers.highlightZone] && GATES[layers.highlightGate]
    ? [xy(ZONES[layers.highlightZone]), xy(GATES[layers.highlightGate])] : null;

  return (
    <svg className="drawn-map" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Mela map: towers, hotspots, desks and exit gates">
      <rect width={W} height={H} fill="#f4efe3" />
      <path d={`M0 ${seaY} Q ${W / 4} ${seaY - 8} ${W / 2} ${seaY} T ${W} ${seaY} V ${H} H 0 Z`} fill="#cfe3ef" />
      <text x={W / 2} y={H - 10} textAnchor="middle" className="sea">Sea (Bay of Bengal)</text>
      {route && <line x1={route[0][0]} y1={route[0][1]} x2={route[1][0]} y2={route[1][1]} className="route" />}

      {Object.entries(GATES).map(([id, g]) => {
        const [x, y] = xy(g), st = layers.gates?.[id] ?? "open", hl = layers.highlightGate === id;
        return (
          <g key={id} className={hl ? "hl" : ""}>
            <rect x={x - 13} y={y - 9} width={26} height={18} rx={3} fill={GATE_COLOR[st]} stroke={hl ? "#111" : "none"} strokeWidth={2} />
            <text x={x} y={y + 4} textAnchor="middle" className="gate-id">{id}</text>
            <text x={x} y={y - 13} textAnchor="middle" className="small">{st === "open" ? "" : st}</text>
          </g>
        );
      })}

      {Object.entries(ZONES).map(([id, z]) => {
        const [x, y] = xy(z), n = searching[id] ?? 0, c = count(id);
        const hot = n > 0 || everywhere, here = layers.highlightZone === id || layers.me === id;
        return (
          <g key={id}>
            <circle cx={x} cy={y} r={15} fill={hot ? "#fbe0de" : "#fff"} stroke={here ? "#111" : hot ? "#b3261e" : "#8a8473"} strokeWidth={here ? 3 : 1.5} />
            <text x={x} y={y + 4} textAnchor="middle" className="zone-id">{id}</text>
            {c !== undefined && <text x={x} y={y + 28} textAnchor="middle" className={c === 0 ? "cnt bad" : "cnt"}>{c} on duty</text>}
            {n > 0 && <text x={x + 13} y={y - 11} className="badge-search">{n}</text>}
          </g>
        );
      })}

      {layers.showHotspots !== false && Object.entries(HOTSPOTS).map(([id, h]) => {
        const [x, y] = xy(h), c = count(id), me = layers.me === id;
        return (
          <g key={id}>
            <path d={`M${x} ${y - 6} L${x + 6} ${y} L${x} ${y + 6} L${x - 6} ${y} Z`} fill={c === 0 ? "#b3261e" : "#1f4d80"} stroke={me ? "#111" : "none"} strokeWidth={2} />
            {c !== undefined && <text x={x + 8} y={y + 4} className={c === 0 ? "cnt bad" : "cnt"}>{c}</text>}
          </g>
        );
      })}

      {layers.showDesks !== false && Object.entries(DESKS).map(([id, d]) => {
        const [x, y] = xy(d);
        return (
          <g key={id}>
            <rect x={x - 7} y={y - 7} width={14} height={14} fill="#fff" stroke="#1d7a46" strokeWidth={2} />
            <path d={`M${x} ${y - 4} V${y + 4} M${x - 4} ${y} H${x + 4}`} stroke="#1d7a46" strokeWidth={2.5} />
          </g>
        );
      })}
    </svg>
  );
}

export function MapLegend({ counts }: { counts?: boolean }) {
  return (
    <p className="legend">
      <span><b className="lg-zone" /> Tower / zone</span>
      <span><b className="lg-hot" /> Hotspot</span>
      <span><b className="lg-desk">◎</b> Help desk</span>
      <span><b className="lg-gate" style={{ background: GATE_COLOR.open }} /> Gate open</span>
      <span><b className="lg-gate" style={{ background: GATE_COLOR.crowded }} /> crowded</span>
      <span><b className="lg-gate" style={{ background: GATE_COLOR.closed }} /> closed</span>
      {counts && <span><b className="lg-search" /> Search open</span>}
    </p>
  );
}
