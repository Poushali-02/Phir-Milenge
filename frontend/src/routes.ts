import walk from "./data/walkways.json";
import { DESKS, GATES, HOTSPOTS, ZONES, distanceM, type LatLng } from "./zones";

/**
 * Walking routes over the walkway network: the same Dijkstra as backend/shared/routes.py,
 * used by mock mode. The deployed app gets routes from the server (GET /public/exits).
 */
type Edge = [string, string] | [string, string, number];
export type Checkpoint = LatLng & { name: string; node: string };
export const CHECKPOINTS = walk.checkpoints as unknown as Record<string, Checkpoint>;
const SPEED = (walk as { speed_m_per_min?: number }).speed_m_per_min ?? 50;
const NODES = walk.nodes as unknown as Record<string, [number, number]>;
const at = (n: string): LatLng => ({ lat: NODES[n][0], lng: NODES[n][1] });

const ADJ: Record<string, [string, number][]> = Object.fromEntries(Object.keys(NODES).map((n) => [n, []]));
for (const e of walk.edges as unknown as Edge[]) {
  const m = distanceM(at(e[0]), at(e[1]));
  ADJ[e[0]].push([e[1], m]);
  if (!e[2]) ADJ[e[1]].push([e[0], m]);
}
const PLACES: Record<string, LatLng & { name: string }> = { ...ZONES, ...GATES, ...HOTSPOTS, ...DESKS };
const ATTACH: Record<string, string> = Object.fromEntries(Object.entries(PLACES).map(([id, p]) => [id,
  Object.keys(NODES).reduce((best, n) => (distanceM(p, at(n)) < distanceM(p, at(best)) ? n : best))]));

/** Dijkstra with a simple binary heap. */
function shortest(src: string, dst: string, blocked: Set<string>): [number, string[]] | null {
  const dist: Record<string, number> = { [src]: 0 };
  const prev: Record<string, string> = {};
  const heap: [number, string][] = [[0, src]];
  const push = (x: [number, string]) => {
    heap.push(x);
    for (let i = heap.length - 1; i > 0;) { const p = (i - 1) >> 1; if (heap[p][0] <= heap[i][0]) break; [heap[p], heap[i]] = [heap[i], heap[p]]; i = p; }
  };
  const pop = () => {
    const top = heap[0], last = heap.pop()!;
    if (heap.length) {
      heap[0] = last;
      for (let i = 0; ;) {
        const l = 2 * i + 1, r = l + 1; let s = i;
        if (l < heap.length && heap[l][0] < heap[s][0]) s = l;
        if (r < heap.length && heap[r][0] < heap[s][0]) s = r;
        if (s === i) break; [heap[s], heap[i]] = [heap[i], heap[s]]; i = s;
      }
    }
    return top;
  };
  while (heap.length) {
    const [du, u] = pop();
    if (u === dst) break;
    if (du > dist[u]) continue;
    for (const [v, m] of ADJ[u]) {
      if (blocked.has(v) && v !== dst) continue;
      if (du + m < (dist[v] ?? Infinity)) { dist[v] = du + m; prev[v] = u; push([du + m, v]); }
    }
  }
  if (dist[dst] === undefined) return null;
  const path = [dst];
  while (path[path.length - 1] !== src) path.push(prev[path[path.length - 1]]);
  return [dist[dst], path.reverse()];
}

export type Route = { metres: number; minutes: number; line: [number, number][]; via: string[]; checkpoints: string[] };

export function route(from: string, to: string, blocked: Iterable<string> = []): Route | null {
  if (!ATTACH[from] || !ATTACH[to]) return null;
  const bset = new Set([...blocked].filter((c) => CHECKPOINTS[c]).map((c) => CHECKPOINTS[c].node));
  const r = shortest(ATTACH[from], ATTACH[to], bset);
  if (!r) return null;
  const [metres, path] = r;
  const inner = path.slice(1, -1), onPath = new Set(inner);
  const marks: Record<string, string> = {};
  for (const [id, n] of Object.entries(ATTACH)) if (id !== from && id !== to) marks[n] = PLACES[id].name;
  for (const c of Object.values(CHECKPOINTS)) marks[c.node] = c.name;
  const via: string[] = [];
  for (const n of inner) if (marks[n] && !via.includes(marks[n])) via.push(marks[n]);
  return {
    metres: Math.round(metres), minutes: Math.max(1, Math.ceil(metres / SPEED)),
    line: path.map((n) => [NODES[n][1], NODES[n][0]] as [number, number]),
    via: via.slice(0, 4), checkpoints: Object.keys(CHECKPOINTS).filter((c) => onPath.has(CHECKPOINTS[c].node)),
  };
}
