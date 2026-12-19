/**
 * Mock backend for VITE_MOCK=1: the same routes and the same rules as the Lambdas
 * (desk isolation, consent gate, two approvals for minors, pickup code, 90 s
 * repeat voting), kept in localStorage so a status link opened in another tab
 * sees the same data. For rehearsals and UI work only; it is not the real policy
 * engine and nothing here leaves the browser.
 */
import type { User } from "./auth";
import { CHECKPOINTS, route, type Route } from "./routes";
import { GATES, HOTSPOTS, ZONES, placeName, zoneOf } from "./zones";

type Node = { person_id: string; name: string; age: number | null; gender?: string; marks: string; district: string; status: string; qr_token?: string; consent?: boolean; photo?: boolean;
  last_seen_zone?: string; share_photo?: boolean };
type Job = { hotspot: string; status: string; offered_to?: string; offered_at?: number; tried: string[] };
type SAlert = { alert_id: string; cluster_id: string; person_id: string; desk_id: string; zone: string | null; urgent: boolean; description: string;
  level: number; level_since: number; created_at: number; last_seen_at: number; status: string; zones: string[]; searchers: Record<string, number>; jobs: Job[] };
type Cluster = { cluster_id: string; desk_id: string; status: string; anchor: string; link: string; nodes: Node[] };
type Pair = { pair_id: string; desk_id: string; missing: [string, string]; found: [string, string]; source: string; score: number | null; status: string; approvers: string[]; code?: string; attempts: number; created_at: number;
  restarters?: string[]; deadline?: number };
type Db = {
  seq: number; clusters: Record<string, Cluster>; pairs: Record<string, Pair>;
  leads: { lead_id: string; desk_id: string; tower_id: string; camp: number | null; cluster_id: string; person_name: string; created_at: number; acked?: boolean }[];
  notices: { text: string; tower_id: string; camp: number | null }[];
  audit: { seq: number; ts: number; actor: string; action: string; target: string; hash: string }[];
  outbox: Record<string, { type: string; text: string; ts: number }[]>;
  votes: Record<string, { ts: number; pid: string }[]>;
  counts: { reported: number; matched: number; reunited: number };
  duty?: Record<string, { location: string; zone: string; until: number; role: string }>;
  alerts?: Record<string, SAlert>;
  gates?: Record<string, { status: string; note: string; updated_at: number }>;
  checkpoints?: Record<string, { status: string; note: string; updated_at: number }>;
};

const KEY = "pm-mock-db";
const now = () => Math.floor(Date.now() / 1000);
const rid = (n = 8) => Array.from(crypto.getRandomValues(new Uint8Array(n)), (b) => b.toString(16).padStart(2, "0")).join("").slice(0, n);
const uuid = () => crypto.randomUUID();

function photo(label: string, hue: number): string {
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="300" height="400"><rect width="300" height="400" fill="hsl(${hue},25%,82%)"/><circle cx="150" cy="150" r="70" fill="hsl(${hue},20%,55%)"/><rect x="60" y="240" width="180" height="160" rx="80" fill="hsl(${hue},20%,55%)"/><text x="150" y="385" font-size="22" text-anchor="middle" font-family="sans-serif">${label}</text></svg>`;
  return `data:image/svg+xml,${encodeURIComponent(svg)}`;
}

function seed(): Db {
  const db: Db = { seq: 905, clusters: {}, pairs: {}, leads: [], notices: [], audit: [], outbox: {}, votes: {}, counts: { reported: 3, matched: 1, reunited: 0 } };
  db.clusters["CLUSTER-905"] = {
    cluster_id: "CLUSTER-905", desk_id: "desk-A", status: "OPEN", anchor: "9830012345", link: "905a905a905a905a905a905a",
    nodes: [
      { person_id: "P-rajesh", name: "Rajesh Mondal", age: 42, marks: "", district: "Paschim Medinipur", status: "safe" },
      { person_id: "P-dadu", name: "Ramesh Mondal", age: 72, marks: "white shawl, cane", district: "Paschim Medinipur", status: "found_unverified", photo: true, consent: true },
      { person_id: "P-dida", name: "Kamala Mondal", age: 68, marks: "red border saree", district: "Paschim Medinipur", status: "missing" },
      { person_id: "P-munni", name: "Munni Mondal", age: 9, marks: "yellow frock", district: "Paschim Medinipur", status: "missing", qr_token: "QR-11111111-2222-4333-8444-555555555555" },
    ],
  };
  db.clusters["FOUND-a1"] = { cluster_id: "FOUND-a1", desk_id: "desk-A", status: "REGISTERED", anchor: "", link: "",
    nodes: [{ person_id: "F-a1", name: "Ramesh", age: 70, marks: "shawl", district: "Medinipur", status: "safe", consent: true, photo: true }] };
  db.pairs["PAIR-demo1"] = { pair_id: "PAIR-demo1", desk_id: "desk-A", missing: ["CLUSTER-905", "P-dadu"], found: ["FOUND-a1", "F-a1"],
    source: "rekognition", score: 96.4, status: "pending_review", approvers: [], attempts: 0, created_at: now() };
  db.clusters["CLUSTER-905"].nodes[2].last_seen_zone = "T4";
  db.clusters["CLUSTER-905"].nodes[2].share_photo = true;
  db.clusters["CLUSTER-905"].nodes[2].photo = true;
  startAlert(db, "CLUSTER-905", db.clusters["CLUSTER-905"].nodes[2]);
  log(db, "system", "Seed", "demo data");
  return db;
}

function load(): Db {
  const raw = localStorage.getItem(KEY);
  return raw ? (JSON.parse(raw) as Db) : seed();
}
function save(db: Db) { localStorage.setItem(KEY, JSON.stringify(db)); }
export function resetMock() { localStorage.removeItem(KEY); }

function log(db: Db, actor: string, action: string, target: string) {
  const prev = db.audit.at(-1)?.hash ?? "0".repeat(16);
  let h = 0;
  for (const ch of prev + actor + action + target) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  db.audit.push({ seq: db.audit.length, ts: now(), actor, action, target, hash: h.toString(16).padStart(8, "0") + rid(8) });
}

function derive(c: Cluster) {
  const open = c.nodes.some((n) => ["missing", "found_unverified", "handover_pending"].includes(n.status));
  const back = c.nodes.some((n) => n.status === "reunited");
  c.status = !open ? (back ? "RESOLVED" : "REGISTERED") : back ? "PARTIALLY_RESOLVED" : "OPEN";
}

function tell(db: Db, cid: string, type: string, text: string) {
  (db.outbox[cid] ??= []).push({ type, text, ts: Date.now() });
}

class E extends Error { constructor(public status: number, m: string) { super(m); } }
const need = (u: User | null, roles: string[]) => {
  if (!u) throw new E(401, "sign in required");
  if (!roles.includes(u.role)) throw new E(403, "not allowed for your role");
  return u;
};
const node = (db: Db, [cid, pid]: [string, string]) => {
  const n = db.clusters[cid]?.nodes.find((x) => x.person_id === pid);
  if (!n) throw new E(404, "not found");
  return n;
};
const minor = (db: Db, p: Pair) => [node(db, p.missing).age, node(db, p.found).age].some((a) => a == null || a < 18);

const strip = (s: string) => s.toLowerCase().normalize("NFKD").replace(/[^a-z0-9 ]/g, " ");

function side(db: Db, ref: [string, string]) {
  const n = node(db, ref);
  return { cluster_id: ref[0], person_id: ref[1], name: n.name, age: n.age ?? undefined, marks: n.marks, district: n.district,
    photo_url: n.photo ? photo(ref[0].startsWith("FOUND") ? "found" : "missing", ref[0].startsWith("FOUND") ? 30 : 200) : null };
}

// ---------------------------------------------------------------- active search (same rules as shared/search.py, demo timings)

const T = { widen1: 120, widen2: 300, noSearcher: 60, offer: 45, searcherTtl: 900 };
const NEIGH = (z: string) => ZONES[z]?.neighbours ?? [];
const urgentAge = (a: number | null) => a == null || a < 14 || a >= 60;
function describe(n: Node) {
  const young = n.age != null && n.age < 18;
  const who = ({ m: young ? "Boy" : "Man", f: young ? "Girl" : "Woman" } as Record<string, string>)[n.gender ?? ""] ?? (young ? "Child" : "Person");
  return [n.age != null ? `${who}, ${n.age}` : `${who}, age unknown`, n.marks, n.district && `from ${n.district}`].filter(Boolean).join(", ");
}
const zonesFor = (z: string | null, lvl: number) => (!z || lvl >= 3 ? ["ALL"] : lvl === 2 ? [z, ...NEIGH(z)] : [z]);

function startAlert(db: Db, cid: string, n: Node) {
  db.alerts ??= {};
  const id = `A-${n.person_id}`;
  if (db.alerts[id]?.status === "open") return;
  const z = n.last_seen_zone && ZONES[n.last_seen_zone] ? n.last_seen_zone : null;
  const a: SAlert = { alert_id: id, cluster_id: cid, person_id: n.person_id, desk_id: db.clusters[cid].desk_id, zone: z, urgent: urgentAge(n.age),
    description: describe(n), level: 0, level_since: now(), created_at: now(), last_seen_at: now(), status: "open", zones: [], searchers: {}, jobs: [] };
  db.alerts[id] = a;
  reach(a, z ? 1 : 3);
}
function reach(a: SAlert, lvl: number) {
  for (const z of zonesFor(a.zone, lvl)) if (!a.zones.includes(z)) a.zones.push(z);
  if (lvl < 3 && a.zone) for (const [h, hs] of Object.entries(HOTSPOTS))
    if (zonesFor(a.zone, lvl).includes(hs.zone) && !a.jobs.some((j) => j.hotspot === h)) a.jobs.push({ hotspot: h, status: "open", tried: [] });
  a.level = lvl; a.level_since = now();
}
const personStatus = (db: Db, a: SAlert) => db.clusters[a.cluster_id]?.nodes.find((n) => n.person_id === a.person_id)?.status;
const isOpen = (db: Db, a: SAlert) => a.status === "open" && personStatus(db, a) === "missing";
const searching = (a: SAlert) => Object.entries(a.searchers).filter(([, t]) => t > now()).map(([v]) => v);
const duties = (db: Db) => Object.entries(db.duty ?? {}).filter(([, d]) => d.until > now());

/** The state machine's tick, run lazily on every search call in mock mode. */
function tickAll(db: Db) {
  for (const a of Object.values(db.alerts ?? {})) {
    if (a.status !== "open") continue;
    const st = personStatus(db, a);
    if (st === "reunited" || st === "safe" || !st) { a.status = "ended"; continue; }
    if (st !== "missing") continue;
    const f = a.urgent ? 0.5 : 1, t = now(), idle = searching(a).length === 0 && t - a.level_since >= T.noSearcher * f;
    if (a.level === 1 && (t - a.created_at >= T.widen1 * f || idle)) reach(a, 2);
    else if (a.level === 2 && (t - a.created_at >= T.widen2 * f || idle)) reach(a, 3);
    const busy = new Set(a.jobs.filter((j) => ["offered", "accepted"].includes(j.status)).map((j) => j.offered_to!));
    for (const j of a.jobs) {
      const expired = j.status === "offered" && t - (j.offered_at ?? 0) >= T.offer;
      if (expired) busy.delete(j.offered_to!);
      if (j.status === "open" || j.status === "uncovered" || expired) offer(db, a, j, busy);
    }
  }
}
function offer(db: Db, a: SAlert, j: Job, busy: Set<string>) {
  const hz = HOTSPOTS[j.hotspot].zone;
  const rank = (d: { location: string; zone: string }) => (d.location === j.hotspot ? 0 : d.zone === hz ? 1 : NEIGH(hz).includes(d.zone) ? 2 : 9);
  const pick = duties(db).filter(([v, d]) => !j.tried.includes(v) && !busy.has(v) && rank(d) < 9).sort((x, y) => rank(x[1]) - rank(y[1]) || x[0].localeCompare(y[0]))[0];
  if (!pick) { j.status = "uncovered"; delete j.offered_to; return; }
  const [v, d] = pick;
  if (!a.zones.includes(d.zone) && !a.zones.includes("ALL")) a.zones.push(d.zone);
  Object.assign(j, { status: "offered", offered_to: v, offered_at: now() }); j.tried.push(v); busy.add(v);
}
/** Cedar's view-search-alert-in-duty-zone rule. */
function canSee(db: Db, u: User, a: SAlert) {
  const d = db.duty?.[u.sub];
  return ["field", "desk"].includes(u.role) && !!d && d.until > now() && isOpen(db, a) && (a.zones.includes(d.zone) || a.zones.includes("ALL"));
}
const alertById = (db: Db, id: string) => { const a = db.alerts?.[id]; if (!a) throw new E(404, "no such search alert"); return a; };

// ---------------------------------------------------------------- exit gates (same rules as shared/exits.py)

const gateStatus = (db: Db, g: string) => db.gates?.[g]?.status ?? "open";
const blockedSet = (db: Db) => new Set(Object.entries(db.checkpoints ?? {}).filter(([, v]) => v.status === "blocked").map(([k]) => k));
const pack = (db: Db, g: string, r: Route) => ({ gate: g, walk_min: r.minutes, metres: r.metres, status: gateStatus(db, g), route: r.line, via: r.via });
function bestOpen(db: Db, zid: string, exclude: string, avoidCrowded: boolean) {
  let best: [string, Route] | null = null;
  for (const g of Object.keys(GATES)) {
    const s = gateStatus(db, g);
    if (g === exclude || s === "closed" || (avoidCrowded && s === "crowded")) continue;
    const r = route(zid, g, blockedSet(db));
    if (r && (!best || r.metres < best[1].metres)) best = [g, r];
  }
  return best ? pack(db, best[0], best[1]) : null;
}
function recommendExit(db: Db, zid: string) {
  const z = ZONES[zid], blocked = blockedSet(db);
  let reason = `${GATES[z.exit].name} is closed.`;
  if (gateStatus(db, z.exit) !== "closed") {
    const r = route(zid, z.exit, blocked);
    if (r) {
      const out: Record<string, unknown> = { ...pack(db, z.exit, r), hint: z.exit_hint, assigned: true };
      const usual = route(zid, z.exit);
      if (usual && r.metres > usual.metres) {
        const names = usual.checkpoints.filter((c) => blocked.has(c)).map((c) => CHECKPOINTS[c].name);
        out.detour = `${names.join(" and ") || "The usual way"} is blocked, so this route goes round it.`;
      }
      if (out.status === "crowded") { const alt = bestOpen(db, zid, z.exit, true); if (alt) out.alternative = alt; }
      return out;
    }
    reason = `The way to ${GATES[z.exit].name} is blocked.`;
  }
  const alt = bestOpen(db, zid, z.exit, false);
  if (!alt) return { gate: null, status: "closed", assigned: false, hint: "No exit can be reached right now. Stay where you are and follow the loudspeaker announcements." };
  return { ...alt, assigned: false, hint: `${reason} Walk to ${GATES[alt.gate].name} instead.` };
}
const checkpointView = (db: Db) => Object.fromEntries(Object.entries(CHECKPOINTS).map(([c, p]) => [c,
  { name: p.name, lat: p.lat, lng: p.lng, status: db.checkpoints?.[c]?.status ?? "open", note: db.checkpoints?.[c]?.note ?? "", updated_at: db.checkpoints?.[c]?.updated_at ?? null }]));
const gateView = (db: Db) => Object.fromEntries(Object.keys(GATES).map((g) => [g, { status: gateStatus(db, g), note: db.gates?.[g]?.note ?? "", updated_at: db.gates?.[g]?.updated_at ?? null }]));

const exitRoutes: [RegExp, string, (db: Db, u: User | null, b: any, m: RegExpMatchArray) => unknown][] = [
  [/^\/public\/exits$/, "GET", (db) => ({
    updates_channel: null, // live: the GateChannelId stack parameter, e.g. the team's own @channel
    gates: Object.fromEntries(Object.entries(GATES).map(([g, p]) => [g, { ...p, ...gateView(db)[g] }])),
    checkpoints: checkpointView(db),
    zones: Object.fromEntries(Object.entries(ZONES).map(([z, v]) => [z, { name: v.name, lat: v.lat, lng: v.lng, exit: recommendExit(db, z) }])),
  })],
  [/^\/map$/, "GET", (db, u) => {
    const me = need(u, ["field", "desk", "admin"]); tickAll(db);
    const on = duties(db).map(([, d]) => d.location);
    const places = [...Object.keys(ZONES), ...Object.keys(HOTSPOTS)].map((id) => ({ id, on_duty: on.filter((l) => l === id).length }));
    const searching: Record<string, number> = {};
    for (const a of Object.values(db.alerts ?? {})) if (isOpen(db, a)) for (const z of a.zones) searching[z] = (searching[z] ?? 0) + 1;
    const d = db.duty?.[me.sub];
    return { places, searching_zones: searching, gates: gateView(db), checkpoints: checkpointView(db), my_location: d && d.until > now() ? d.location : null };
  }],
  [/^\/gates\/([^/]+)$/, "POST", (db, u, b, m) => {
    const me = need(u, ["admin"]);
    if (!GATES[m[1]]) throw new E(404, "not found");
    if (!["open", "crowded", "closed"].includes(b.status)) throw new E(400, "status must be open, crowded or closed");
    (db.gates ??= {})[m[1]] = { status: b.status, note: String(b.note ?? "").slice(0, 120), updated_at: now() };
    log(db, me.sub, "SetGateStatus", m[1]);
    return { gate_id: m[1], status: b.status };
  }],
  [/^\/checkpoints\/([^/]+)$/, "POST", (db, u, b, m) => {
    const me = need(u, ["admin"]);
    if (!CHECKPOINTS[m[1]]) throw new E(404, "not found");
    if (!["open", "blocked"].includes(b.status)) throw new E(400, "status must be open or blocked");
    (db.checkpoints ??= {})[m[1]] = { status: b.status, note: String(b.note ?? "").slice(0, 120), updated_at: now() };
    log(db, me.sub, "SetCheckpointStatus", m[1]);
    return { checkpoint_id: m[1], status: b.status };
  }],
];

const searchRoutes: [RegExp, string, (db: Db, u: User | null, b: any, m: RegExpMatchArray) => unknown][] = [
  [/^\/duty$/, "GET", (db, u) => { const me = need(u, ["field", "desk", "admin"]); const d = db.duty?.[me.sub];
    return { duty: d && d.until > now() ? { ...d, place: placeName(d.location) } : null }; }],
  [/^\/duty$/, "POST", (db, u, b) => {
    const me = need(u, ["field", "desk"]);
    db.duty ??= {};
    if (!b.location) { delete db.duty[me.sub]; log(db, me.sub, "CheckOut", "-"); return { duty: null }; }
    const zone = zoneOf(String(b.location));
    if (!zone) throw new E(400, `unknown zone or hotspot: ${b.location}`);
    db.duty[me.sub] = { location: b.location, zone, until: now() + 12 * 3600, role: me.role };
    log(db, me.sub, "CheckIn", b.location);
    return { duty: { ...db.duty[me.sub], place: placeName(b.location) } };
  }],
  [/^\/search$/, "GET", (db, u) => {
    const me = need(u, ["field", "desk", "admin"]);
    tickAll(db);
    const d = db.duty?.[me.sub];
    if (!d || d.until <= now()) return { duty: null, alerts: [], jobs: [] };
    const vis = Object.values(db.alerts ?? {}).filter((a) => canSee(db, me, a)).sort((x, y) => Number(y.urgent) - Number(x.urgent) || x.created_at - y.created_at);
    const alerts = vis.map((a) => { const n = node(db, [a.cluster_id, a.person_id]);
      return { alert_id: a.alert_id, description: a.description, name: n.name, age: n.age, marks: n.marks, district: n.district,
        last_seen: placeName(a.zone), minutes_ago: Math.floor((now() - a.last_seen_at) / 60), urgent: a.urgent, level: a.level,
        searching: searching(a).length, me_searching: searching(a).includes(me.sub), has_photo: !!(n.share_photo && n.photo),
        zone: a.zone, zones: a.zones }; });
    const jobs = vis.flatMap((a) => a.jobs.filter((j) => j.offered_to === me.sub && ["offered", "accepted"].includes(j.status)).map((j) => ({
      alert_id: a.alert_id, hotspot: j.hotspot, place: placeName(j.hotspot), status: j.status, description: a.description, urgent: a.urgent,
      seconds_left: j.status === "offered" ? Math.max(0, T.offer - (now() - (j.offered_at ?? 0))) : null })));
    return { duty: { ...d, place: placeName(d.location) }, alerts, jobs };
  }],
  [/^\/alerts\/([^/]+)\/join$/, "POST", (db, u, _b, m) => {
    const me = need(u, ["field", "desk"]); const a = alertById(db, m[1]);
    if (!canSee(db, me, a)) throw new E(403, "not allowed: this alert has not reached your zone, or the person is no longer missing");
    a.searchers[me.sub] = now() + T.searcherTtl; log(db, me.sub, "JoinSearch", a.alert_id); return { searching: true };
  }],
  [/^\/alerts\/([^/]+)\/leave$/, "POST", (db, u, _b, m) => { const me = need(u, ["field", "desk"]); delete alertById(db, m[1]).searchers[me.sub]; return { searching: false }; }],
  [/^\/alerts\/([^/]+)\/photo$/, "GET", (db, u, _b, m) => {
    const me = need(u, ["field", "desk"]); const a = alertById(db, m[1]); const n = node(db, [a.cluster_id, a.person_id]);
    if (!canSee(db, me, a) || !searching(a).includes(me.sub) || !n.share_photo) throw new E(403, "not allowed: tap I'm searching first (photo only if the family agreed)");
    log(db, me.sub, "ViewSearchPhoto", a.alert_id); return { photo_url: photo("missing", 200) };
  }],
  [/^\/alerts\/([^/]+)\/jobs\/([^/]+)$/, "POST", (db, u, b, m) => {
    const me = need(u, ["field", "desk"]); const a = alertById(db, m[1]);
    const j = a.jobs.find((x) => x.hotspot === m[2]);
    if (!j || j.offered_to !== me.sub || !isOpen(db, a)) throw new E(403, "not allowed: this job is not offered to you, or the person is no longer missing");
    const flow: Record<string, [string, string]> = { accept: ["offered", "accepted"], decline: ["offered", "open"], checked: ["accepted", "checked"], found: ["accepted", "found"] };
    const step = flow[b.action]; if (!step) throw new E(400, "action must be accept, decline, checked or found");
    if (j.status !== step[0]) throw new E(409, `job is no longer ${step[0]} for you`);
    j.status = step[1];
    if (step[1] === "open") { delete j.offered_to; offer(db, a, j, new Set(a.jobs.filter((x) => ["offered", "accepted"].includes(x.status)).map((x) => x.offered_to!))); }
    log(db, me.sub, `SearchJob:${b.action}`, `${a.alert_id}/${j.hotspot}`);
    return { hotspot: j.hotspot, status: step[1] };
  }],
  [/^\/alerts\/([^/]+)\/found$/, "POST", (db, u, _b, m) => {
    const me = need(u, ["field", "desk"]); const a = alertById(db, m[1]);
    if (!canSee(db, me, a)) throw new E(403, "not allowed: alert not in your zone, or the person is no longer missing");
    const n = node(db, [a.cluster_id, a.person_id]);
    log(db, me.sub, "SearchFound", a.alert_id);
    return { alert_id: a.alert_id, prefill: { name: n.name, age: n.age, marks: n.marks, district: n.district } };
  }],
  [/^\/alerts\/desk$/, "GET", (db, u) => {
    const me = need(u, ["desk", "admin"]); tickAll(db);
    const alerts = Object.values(db.alerts ?? {}).filter((a) => a.status === "open" && (me.role === "admin" || a.desk_id === me.deskId)).map((a) => {
      const n = node(db, [a.cluster_id, a.person_id]);
      return { alert_id: a.alert_id, cluster_id: a.cluster_id, desk_id: a.desk_id, description: a.description, name: n.name, person_status: n.status,
        urgent: a.urgent, level: a.level, minutes_open: Math.floor((now() - a.created_at) / 60),
        zones: a.zones.map((z) => (z === "ALL" ? "All zones" : placeName(z))), searching: searching(a).length,
        jobs: a.jobs.map((j) => ({ place: placeName(j.hotspot), status: j.status })) };
    });
    return { alerts };
  }],
  [/^\/coverage$/, "GET", (db, u) => {
    need(u, ["desk", "admin"]);
    const on = duties(db).map(([, d]) => d.location);
    return { places: Object.entries(ZONES).flatMap(([zid, z]) => [
      { id: zid, kind: "zone", name: z.name, zone: zid, on_duty: on.filter((l) => l === zid).length },
      ...Object.entries(HOTSPOTS).filter(([, h]) => h.zone === zid).map(([hid, h]) => ({ id: hid, kind: "hotspot", name: h.name, zone: zid, on_duty: on.filter((l) => l === hid).length })),
    ]) };
  }],
  [/^\/pairs\/([^/]+)\/restart$/, "POST", (db, u, _b, m) => {
    const me = need(u, ["desk"]); const p = db.pairs[m[1]];
    if (!p || p.desk_id !== me.deskId || p.status !== "escalated") throw new E(403, "not allowed: restart (not escalated, not your desk, or you already agreed)");
    p.restarters ??= [];
    if (p.restarters.includes(me.sub)) throw new E(409, "this handover is not escalated, or you already agreed");
    p.restarters.push(me.sub); log(db, me.sub, "ApproveRestart", p.pair_id);
    if (minor(db, p) && p.restarters.length < 2) return { status: "escalated", restart_approvals: 1, needs: "a second volunteer must also agree (minor or age unknown)" };
    const n = node(db, p.missing), c = db.clusters[p.missing[0]];
    p.status = "handover_pending"; p.restarters = []; p.attempts = 0; p.deadline = now() + 300;
    p.code = String(Math.floor(Math.random() * 10000)).padStart(4, "0");
    tell(db, c.cluster_id, "handover", `New pickup code for ${n.name} at desk ${p.desk_id}: ${p.code}`);
    log(db, me.sub, "RestartHandover", p.pair_id);
    return { status: "handover_pending", restarts: 1 };
  }],
];

const routes: [RegExp, string, (db: Db, u: User | null, b: any, m: RegExpMatchArray) => unknown][] = [
  [/^\/clusters$/, "POST", (db, u, b) => {
    const me = need(u, ["desk"]);
    const anchor = String(b.anchor_contact ?? "").replace(/\D/g, "").slice(-10);
    if (!anchor) throw new E(400, "anchor_contact required");
    const existing = Object.values(db.clusters).find((c) => c.anchor === anchor && c.status !== "RESOLVED");
    const mk = (m: any): Node => ({ person_id: `P-${rid(6)}`, name: m.name, age: m.age ?? null, gender: m.gender ?? "", marks: m.marks ?? "", district: m.district ?? "",
      status: m.status ?? "missing", last_seen_zone: m.last_seen_zone || undefined, share_photo: !!m.share_photo, ...(m.with_band ? { qr_token: `QR-${uuid()}` } : {}) });
    const nodes = (b.members ?? []).map(mk);
    db.counts.reported += nodes.filter((n: Node) => n.status === "missing").length;
    let c = existing;
    if (c) c.nodes.push(...nodes);
    else {
      c = { cluster_id: `CLUSTER-${++db.seq}`, desk_id: me.deskId, status: "", anchor, link: rid(24), nodes };
      db.clusters[c.cluster_id] = c;
    }
    derive(c);
    log(db, me.sub, existing ? "JoinCluster" : "CreateCluster", c.cluster_id);
    const cc = c;
    nodes.filter((n: Node) => n.status === "missing").forEach((n: Node) => startAlert(db, cc.cluster_id, n));
    return { cluster_id: c.cluster_id, deduplicated: !!existing, nodes, search_alerts: nodes.filter((n: Node) => n.status === "missing").map((n: Node) => `A-${n.person_id}`), status_link: `${location.origin}/status/${c.link}`,
      telegram_link: `https://t.me/phir_milenge_demo_bot?start=${rid(24)}` };
  }],
  [/^\/clusters\/([^/]+)\/nodes\/([^/]+)\/consent$/, "POST", (db, u, b, m) => {
    const me = need(u, ["desk"]);
    if (b.said_yes !== true) throw new E(422, "spoken 'yes' clip required");
    node(db, [m[1], m[2]]).consent = true;
    log(db, me.sub, "RecordConsent", `${m[1]}/${m[2]}`);
    return { consent_recorded: true };
  }],
  [/^\/clusters\/([^/]+)\/nodes\/([^/]+)\/photo$/, "POST", (db, u, b, m) => {
    const me = need(u, ["desk"]);
    const n = node(db, [m[1], m[2]]);
    if (b.action === "consent-upload-url") return { upload_url: "mock://", key: `consent/${m[1]}/x.webm` };
    if (!n.consent) throw new E(403, "not allowed: photo before spoken consent is recorded");
    if (b.action === "index") { n.photo = true; log(db, me.sub, "IndexFace", `${m[1]}/${m[2]}`); return { indexed: true }; }
    return { upload_url: "mock://", key: "missing/x.jpg" };
  }],
  [/^\/qr\/scan$/, "POST", (db, u, b) => {
    const me = need(u, ["field", "desk"]);
    const tok = String(b.qr_token ?? "");
    if (!/^QR-[0-9a-f-]{36}$/.test(tok)) throw new E(400, "not a Phir Milenge band");
    const c = Object.values(db.clusters).find((x) => x.nodes.some((n) => n.qr_token === tok));
    if (!c) throw new E(404, "band not registered: use Found Intake instead");
    const n = c.nodes.find((x) => x.qr_token === tok)!;
    const person = { name: n.name, age: n.age, marks: n.marks };
    if (["found_unverified", "handover_pending", "reunited"].includes(n.status)) return { already: n.status, cluster_id: c.cluster_id, person };
    n.status = "found_unverified"; derive(c); db.counts.matched++;
    const p: Pair = { pair_id: `PAIR-${rid(6)}`, desk_id: me.deskId, missing: [c.cluster_id, n.person_id], found: [c.cluster_id, n.person_id],
      source: "qr_band", score: 100, status: "pending_review", approvers: [], attempts: 0, created_at: now() };
    db.pairs[p.pair_id] = p;
    tell(db, c.cluster_id, "found", `${n.name} was found by band at camp ${me.campId}. Stay where you are; a pickup code is coming.`);
    log(db, me.sub, "ScanQr", `${c.cluster_id}/${n.person_id}`);
    return { cluster_id: c.cluster_id, pair_id: p.pair_id, person, next: "Keep the person at the desk. The desk will confirm and start handover." };
  }],
  [/^\/found\/upload-url$/, "POST", (_db, u, b) => {
    need(u, ["field", "desk"]);
    return { intake_id: b.intake_id ?? `FND-${rid(12)}`, upload_url: "mock://", key: `found/x/${b.kind}` };
  }],
  [/^\/found$/, "POST", (db, u, b) => {
    const me = need(u, ["field", "desk"]);
    if (b.said_yes !== true) throw new E(422, "no consent recorded: nothing was stored");
    const cid = `FOUND-${rid(6)}`, pid = `F-${rid(6)}`;
    db.clusters[cid] = { cluster_id: cid, desk_id: me.deskId, status: "REGISTERED", anchor: "", link: "",
      nodes: [{ person_id: pid, name: b.name_heard ?? "", age: b.approx_age ?? null, marks: b.marks ?? "", district: b.typed_district ?? "", status: "safe", consent: true, photo: true }] };
    log(db, me.sub, "RecordConsent", `${cid}/${pid}`);
    if (b.alert_id) {
      tickAll(db);
      const a = alertById(db, String(b.alert_id));
      if (!canSee(db, me, a)) throw new E(403, "not allowed: this alert is not in your zone or the person is no longer missing");
      const p: Pair = { pair_id: `PAIR-${rid(6)}`, desk_id: me.deskId, missing: [a.cluster_id, a.person_id], found: [cid, pid],
        source: "search_alert", score: null, status: "pending_review", approvers: [], attempts: 0, created_at: now() };
      db.pairs[p.pair_id] = p; node(db, p.missing).status = "found_unverified"; derive(db.clusters[a.cluster_id]); db.counts.matched++;
      tell(db, a.cluster_id, "found", "A volunteer may have found your family member. A desk is checking now; stay where you are.");
      return { found_id: pid, queued: true, pair_id: p.pair_id, next: "Sent to the desk as a match for the search alert." };
    }
    // Stand-in for Rekognition + rapidfuzz: propose missing people whose name or district matches.
    const heard = strip(`${b.name_heard ?? ""} ${b.typed_district ?? ""}`);
    for (const c of Object.values(db.clusters)) for (const n of c.nodes) {
      if (n.status !== "missing") continue;
      const hit = strip(n.name).split(" ").some((w) => w.length > 2 && heard.includes(w)) || (!!n.district && heard.includes(strip(n.district).split(" ").at(-1)!));
      if (!hit) continue;
      const p: Pair = { pair_id: `PAIR-${rid(6)}`, desk_id: me.deskId, missing: [c.cluster_id, n.person_id], found: [cid, pid],
        source: "typed_details", score: 84, status: "pending_review", approvers: [], attempts: 0, created_at: now() };
      db.pairs[p.pair_id] = p; n.status = "found_unverified"; derive(c); db.counts.matched++;
    }
    return { found_id: pid, queued: true, next: "Candidates will appear in the desk's verification queue." };
  }],
  [/^\/queue$/, "GET", (db, u) => {
    const me = need(u, ["desk"]);
    for (const p of Object.values(db.pairs)) if (p.status === "handover_pending" && p.deadline && now() > p.deadline) {
      p.status = "escalated"; log(db, "system", "EscalateHandover", p.pair_id);
    }
    const pairs = Object.values(db.pairs).filter((p) => p.desk_id === me.deskId && ["pending_review", "handover_pending", "escalated"].includes(p.status))
      .map((p) => ({ type: "PAIR", pair_id: p.pair_id, status: p.status, source: p.source, score: p.score, approvers: p.approvers.length,
        restart_approvals: p.restarters?.length ?? 0, locked: p.attempts >= 3,
        missing: side(db, p.missing), found: side(db, p.found), created_at: p.created_at }));
    const leads = db.leads.filter((l) => l.desk_id === me.deskId && !l.acked).map((l) => ({ type: "LEAD", ...l }));
    return { desk_id: me.deskId, items: [...leads, ...pairs] };
  }],
  [/^\/pairs\/([^/]+)\/decision$/, "POST", (db, u, b, m) => {
    const me = need(u, ["desk"]);
    const p = db.pairs[m[1]];
    if (!p || p.desk_id !== me.deskId) throw new E(403, "not allowed: not your desk");
    const n = node(db, p.missing), c = db.clusters[p.missing[0]];
    if (b.decision === "not_same") {
      p.status = "rejected"; if (n.status === "found_unverified") n.status = "missing"; derive(c);
      log(db, me.sub, "RejectPair", p.pair_id); return { status: "rejected" };
    }
    if (p.approvers.includes(me.sub)) throw new E(403, "not allowed: approve (already approved by you, or not your desk)");
    p.approvers.push(me.sub);
    log(db, me.sub, "ApprovePair", p.pair_id);
    if (minor(db, p) && p.approvers.length < 2) return { status: "pending_review", approvals: 1, needs: "a second volunteer must also approve (minor or age unknown)" };
    p.status = "handover_pending"; n.status = "handover_pending"; derive(c);
    p.code = String(Math.floor(Math.random() * 10000)).padStart(4, "0"); p.attempts = 0; p.deadline = now() + 300;
    tell(db, c.cluster_id, "handover", `${n.name} is waiting at desk ${p.desk_id}. Go there and say this pickup code to the volunteer: ${p.code}`);
    log(db, me.sub, "StartHandover", p.pair_id);
    return { status: "handover_pending", approvals: p.approvers.length };
  }],
  [/^\/pairs\/([^/]+)\/context$/, "GET", (db, u, _b, m) => {
    const me = need(u, ["desk"]);
    const p = db.pairs[m[1]];
    if (!p || p.desk_id !== me.deskId || p.status !== "pending_review") throw new E(403, "not allowed: family context without an active pair");
    const c = db.clusters[p.missing[0]];
    log(db, me.sub, "ViewClusterContext", c.cluster_id);
    return { cluster_id: c.cluster_id, status: c.status, members: c.nodes.map(({ person_id, name, age, marks, status }) => ({ person_id, name, age, marks, status })) };
  }],
  [/^\/pairs\/([^/]+)\/confirm$/, "POST", (db, u, b, m) => {
    const me = need(u, ["desk"]);
    const p = db.pairs[m[1]];
    if (!p || p.desk_id !== me.deskId) throw new E(403, "not allowed: confirm handover");
    if (p.attempts >= 3) throw new E(409, "locked after wrong codes; control room informed");
    if (p.status !== "handover_pending") throw new E(409, "handover escalated: send a new pickup code first");
    if (String(b.code) !== p.code) {
      p.attempts++; log(db, me.sub, "PickupCodeWrong", p.pair_id);
      if (p.attempts >= 3) p.status = "escalated";
      throw new E(409, `wrong code (${3 - p.attempts} tries left)`);
    }
    p.status = "reunited"; const n = node(db, p.missing); n.status = "reunited"; const c = db.clusters[p.missing[0]]; derive(c);
    db.counts.reunited++;
    tell(db, c.cluster_id, "reunited", `Reunited. Phir milenge!${c.status === "RESOLVED" ? "" : " We are still looking for the others in your family."}`);
    log(db, me.sub, "ConfirmHandover", p.pair_id);
    return { ok: true, reason: "confirmed" };
  }],
  [/^\/leads\/([^/]+)\/ack$/, "POST", (db, u, _b, m) => {
    need(u, ["desk"]);
    const l = db.leads.find((x) => x.lead_id === m[1]); if (l) l.acked = true;
    return { acked: true };
  }],
  [/^\/notices$/, "GET", (db, u) => { need(u, ["desk", "field", "admin"]); return { notices: [...db.notices].reverse().slice(0, 20) }; }],
  [/^\/ishaara\/segments$/, "POST", (db, u, b) => {
    const me = need(u, ["field", "desk"]);
    const text = strip(String(b.text ?? "")), tower = String(b.tower_id), ts = Number(b.ts);
    const camp = Number(text.match(/(?:camp|kaimp|shivir)\s*(?:number|no)?\s*(\d+)/)?.[1] ?? NaN);
    const missing = Object.values(db.clusters).flatMap((c) => c.nodes.filter((n) => n.status === "missing").map((n) => ({ c, n })));
    const hits = missing.filter(({ n }) => strip(n.name).split(" ").filter((w) => w.length > 2).every((w) => text.includes(w)));
    if (hits.length !== 1) return { decisions: [] }; // none, or ambiguous: fail closed
    const { c, n } = hits[0];
    const v = (db.votes[tower] = (db.votes[tower] ?? []).filter((x) => ts - x.ts <= 90));
    v.push({ ts, pid: n.person_id });
    const where = Number.isNaN(camp) ? "" : ` (camp ${camp})`;
    if (v.filter((x) => x.pid === n.person_id).length >= 2) {
      db.votes[tower] = v.filter((x) => x.pid !== n.person_id);
      db.leads.push({ lead_id: `LEAD-${rid(6)}`, desk_id: c.desk_id, tower_id: tower, camp: Number.isNaN(camp) ? null : camp, cluster_id: c.cluster_id, person_name: n.name, created_at: now() });
      const msg = `Announcement about your family member at Tower ${tower}${where}. Go to the desk.`;
      tell(db, c.cluster_id, "announcement", msg);
      log(db, me.sub, "IshaaraConfirmed", c.cluster_id);
      return { decisions: [{ kind: "confirmed", message: msg }] };
    }
    const msg = `Possible announcement near Tower ${tower} — check with desk`;
    db.notices.push({ text: msg, tower_id: tower, camp: Number.isNaN(camp) ? null : camp });
    return { decisions: [{ kind: "possible", message: msg }] };
  }],
  [/^\/privacy\/audit$/, "GET", (db, u) => {
    need(u, ["desk", "admin"]);
    return { chain: { ok: true, length: db.audit.length, first_bad_seq: null, reason: "" }, entries: db.audit.slice(-100),
      s3_lifecycle: [{ id: "purge-all-media-after-retention", days: 7, status: "Enabled" }], dynamodb_ttl: { status: "ENABLED", attribute: "expires_at" } };
  }],
  [/^\/privacy\/deny-test$/, "POST", (db, u) => {
    const me = need(u, ["desk", "admin", "field"]);
    log(db, me.sub, "CedarDenyTest", me.deskId);
    const other = me.deskId === "desk-B" ? "desk-A" : "desk-B";
    return { results: [
      { test: "Browse all faces in the missing collection", action: "BrowseFaces", decision: "DENY", policy: [] },
      { test: `Read a cluster owned by ${other}`, action: "ReadCluster", decision: "DENY", policy: [] },
      { test: "Open family context with no active pair", action: "ViewClusterContext", decision: "DENY", policy: [] },
    ] };
  }],
  [/^\/control-room\/records$/, "GET", (db, u) => {
    const me = need(u, ["admin"]);
    log(db, me.sub, "ReadControlRoom", "main");
    const records = Object.values(db.clusters)
      .filter((c) => c.cluster_id.startsWith("CLUSTER-"))
      .flatMap((c) => c.nodes.filter((n) => n.status !== "safe").map((n) => ({
        cluster_id: c.cluster_id, person_id: n.person_id, name: n.name, age: n.age,
        gender: "", district: n.district, marks: n.marks, status: n.status,
        desk_id: c.desk_id, anchor_contact: c.anchor, anchor_linked: false,
        created_by: "desk-demo", found_at_desk: "", found_by: "", created_at: 0,
      })));
    return { records };
  }],
  [/^\/public\/counts$/, "GET", (db) => ({ ...db.counts, waiting: Math.max(db.counts.reported - db.counts.reunited, 0), retention_days: 7 })],
  [/^\/public\/status\/([^/]+)$/, "GET", (db, _u, _b, m) => {
    const c = Object.values(db.clusters).find((x) => x.link === m[1]);
    if (!c) throw new E(404, "link expired");
    const LABEL: Record<string, string> = { safe: "With family", missing: "Searching", found_unverified: "Possible match — being checked", handover_pending: "FOUND — go to the desk", reunited: "Reunited" };
    return { cluster_id: c.cluster_id, status: c.status, members: c.nodes.map((n) => ({ name: n.name.split(" ")[0], status: n.status, label: LABEL[n.status] })) };
  }],
];

/** Messages the real system would send by Telegram / WebSocket, for the mock status page. */
export function mockOutbox(token: string, since: number) {
  const db = load();
  const c = Object.values(db.clusters).find((x) => x.link === token);
  return c ? (db.outbox[c.cluster_id] ?? []).filter((m) => m.ts > since) : [];
}

export async function mockApi<T>(method: string, path: string, body: unknown, user: User | null): Promise<T> {
  await new Promise((r) => setTimeout(r, 150));
  const db = load();
  for (const [re, m, fn] of [...exitRoutes, ...searchRoutes, ...routes]) {
    const hit = path.match(re);
    if (hit && m === method) {
      try {
        const out = fn(db, user, body ?? {}, hit);
        save(db);
        return out as T;
      } catch (e) {
        save(db);
        const { ApiError } = await import("./api");
        throw new ApiError(e instanceof E ? e.status : 500, (e as Error).message);
      }
    }
  }
  throw new Error(`mock: no route ${method} ${path}`);
}
