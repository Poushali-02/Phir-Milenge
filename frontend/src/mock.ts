/**
 * Mock backend for VITE_MOCK=1: the same routes and the same rules as the Lambdas
 * (desk isolation, consent gate, two approvals for minors, pickup code, 90 s
 * repeat voting), kept in localStorage so a status link opened in another tab
 * sees the same data. For rehearsals and UI work only; it is not the real policy
 * engine and nothing here leaves the browser.
 */
import type { User } from "./auth";

type Node = { person_id: string; name: string; age: number | null; marks: string; district: string; status: string; qr_token?: string; consent?: boolean; photo?: boolean };
type Cluster = { cluster_id: string; desk_id: string; status: string; anchor: string; link: string; nodes: Node[] };
type Pair = { pair_id: string; desk_id: string; missing: [string, string]; found: [string, string]; source: string; score: number | null; status: string; approvers: string[]; code?: string; attempts: number; created_at: number };
type Db = {
  seq: number; clusters: Record<string, Cluster>; pairs: Record<string, Pair>;
  leads: { lead_id: string; desk_id: string; tower_id: string; camp: number | null; cluster_id: string; person_name: string; created_at: number; acked?: boolean }[];
  notices: { text: string; tower_id: string; camp: number | null }[];
  audit: { seq: number; ts: number; actor: string; action: string; target: string; hash: string }[];
  outbox: Record<string, { type: string; text: string; ts: number }[]>;
  votes: Record<string, { ts: number; pid: string }[]>;
  counts: { reported: number; matched: number; reunited: number };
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


const routes: [RegExp, string, (db: Db, u: User | null, b: any, m: RegExpMatchArray) => unknown][] = [
  [/^\/clusters$/, "POST", (db, u, b) => {
    const me = need(u, ["desk"]);
    const anchor = String(b.anchor_contact ?? "").replace(/\D/g, "").slice(-10);
    if (!anchor) throw new E(400, "anchor_contact required");
    const existing = Object.values(db.clusters).find((c) => c.anchor === anchor && c.status !== "RESOLVED");
    const mk = (m: any): Node => ({ person_id: `P-${rid(6)}`, name: m.name, age: m.age ?? null, marks: m.marks ?? "", district: m.district ?? "",
      status: m.status ?? "missing", ...(m.with_band ? { qr_token: `QR-${uuid()}` } : {}) });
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
    return { cluster_id: c.cluster_id, deduplicated: !!existing, nodes, status_link: `${location.origin}/status/${c.link}`,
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
    const pairs = Object.values(db.pairs).filter((p) => p.desk_id === me.deskId && ["pending_review", "handover_pending"].includes(p.status))
      .map((p) => ({ type: "PAIR", pair_id: p.pair_id, status: p.status, source: p.source, score: p.score, approvers: p.approvers.length,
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
    p.code = String(Math.floor(Math.random() * 10000)).padStart(4, "0"); p.attempts = 0;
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
    if (String(b.code) !== p.code) { p.attempts++; log(db, me.sub, "PickupCodeWrong", p.pair_id); throw new E(409, `wrong code (${3 - p.attempts} tries left)`); }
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
  for (const [re, m, fn] of routes) {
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
