import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import type { User } from "../auth";
import { Badge, Card, ErrorBox, errMsg } from "../components/ui";

type Side = { cluster_id: string; person_id: string; name?: string; age?: number; marks?: string; district?: string; photo_url?: string | null };
type Pair = { type: "PAIR"; pair_id: string; status: string; source: string; score?: number; approvers: number; missing: Side; found: Side; created_at: number };
type Lead = { type: "LEAD"; lead_id: string; tower_id: string; camp?: number; cluster_id: string; person_name?: string; created_at: number };
type Item = Pair | Lead;
type Member = { person_id: string; name: string; age?: number; marks?: string; status: string };

const SOURCE: Record<string, string> = {
  qr_band: "QR band (exact)", rekognition: "Face similarity", typed_details: "Name/place/age", voice_note: "Voice note",
};

export function Queue({ user }: { user: User }) {
  const [items, setItems] = useState<Item[]>([]);
  const [notices, setNotices] = useState<{ text: string }[]>([]);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [q, n] = await Promise.all([
        api<{ items: Item[] }>("GET", "/queue"),
        api<{ notices: { text: string }[] }>("GET", "/notices"),
      ]);
      setItems(q.items);
      setNotices(n.notices);
      setErr(null);
    } catch (e) { setErr(errMsg(e)); }
  }, []);

  useEffect(() => {
    load();
    const t = setInterval(load, 8000);
    return () => clearInterval(t);
  }, [load]);

  const pending = items.filter((i): i is Pair => i.type === "PAIR" && i.status === "pending_review");
  const handovers = items.filter((i): i is Pair => i.type === "PAIR" && i.status === "handover_pending");
  const escalated = items.filter((i): i is Pair => i.type === "PAIR" && i.status === "escalated");
  const leads = items.filter((i): i is Lead => i.type === "LEAD");

  return (
    <>
      <h1>Verification queue <small>desk {user.deskId}</small></h1>
      <ErrorBox error={err} />
      {notices.slice(0, 3).map((n, i) => <Card key={i} tone="warn">📢 {n.text}</Card>)}
      {escalated.map((p) => <Escalated key={p.pair_id} pair={p} onDone={load} />)}
      {handovers.map((p) => <Handover key={p.pair_id} pair={p} onDone={load} />)}
      {leads.map((l) => <LeadCard key={l.lead_id} lead={l} onDone={load} />)}
      {pending.length === 0 && handovers.length === 0 && escalated.length === 0 && leads.length === 0 && <p className="muted">Nothing waiting. Refreshes every few seconds.</p>}
      {pending.map((p) => <PairCard key={p.pair_id} pair={p} me={user} onDone={load} />)}
    </>
  );
}

function Person({ side, title }: { side: Side; title: string }) {
  return (
    <div className="person">
      <h3>{title}</h3>
      {side.photo_url ? <img src={side.photo_url} alt="" /> : <div className="nophoto">no photo</div>}
      <dl>
        <dt>Name</dt><dd>{side.name || "—"}</dd>
        <dt>Age</dt><dd>{side.age ?? "unknown"}</dd>
        <dt>Marks</dt><dd>{side.marks || "—"}</dd>
        <dt>District</dt><dd>{side.district || "—"}</dd>
      </dl>
    </div>
  );
}

function PairCard({ pair, onDone }: { pair: Pair; me: User; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [family, setFamily] = useState<Member[] | null>(null);

  async function decide(decision: "same" | "not_same") {
    setBusy(true); setErr(null);
    try {
      const r = await api<{ status: string; needs?: string }>("POST", `/pairs/${pair.pair_id}/decision`, { decision });
      if (r.needs) setMsg(r.needs); else onDone();
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  }

  async function context() {
    setErr(null);
    try {
      const r = await api<{ members: Member[] }>("GET", `/pairs/${pair.pair_id}/context`);
      setFamily(r.members);
    } catch (e) { setErr(errMsg(e)); }
  }

  const minorish = [pair.missing.age, pair.found.age].some((a) => a === undefined || a === null || a < 18);
  return (
    <Card title={<>
      Possible match <Badge>{SOURCE[pair.source] ?? pair.source}{pair.score != null && pair.source !== "qr_band" ? ` · ${Math.round(pair.score)}` : ""}</Badge>
      {minorish && <Badge tone="warn">needs 2 approvals</Badge>}
      {pair.approvers > 0 && <Badge tone="ok">{pair.approvers} approved</Badge>}
    </>}>
      <div className="side-by-side">
        <Person side={pair.missing} title={`Reported missing · ${pair.missing.cluster_id}`} />
        <Person side={pair.found} title="Found here" />
      </div>
      <p className="muted">A model only suggested this. You decide. Ask the person their name, village, and a family member's name.</p>
      {family && (
        <div className="family">
          <strong>Family {pair.missing.cluster_id}</strong> (logged view)
          <ul>{family.map((m) => <li key={m.person_id}>{m.name}{m.age ? `, ${m.age}` : ""} — {m.status.replace("_", " ")}{m.marks ? ` (${m.marks})` : ""}</li>)}</ul>
        </div>
      )}
      {msg && <p className="notice">{msg}</p>}
      <ErrorBox error={err} />
      <div className="row">
        <button className="big ok" disabled={busy} onClick={() => decide("same")}>✓ Same person</button>
        <button className="big danger" disabled={busy} onClick={() => decide("not_same")}>✗ Not the same</button>
        {!family && <button onClick={context}>View family context</button>}
      </div>
    </Card>
  );
}

function Handover({ pair, onDone }: { pair: Pair; onDone: () => void }) {
  const [code, setCode] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [ok, setOk] = useState(false);
  async function confirm() {
    setErr(null);
    try {
      await api("POST", `/pairs/${pair.pair_id}/confirm`, { code });
      setOk(true);
      setTimeout(onDone, 1500);
    } catch (e) { setErr(errMsg(e)); }
  }
  return (
    <Card tone={ok ? "ok" : "warn"} title={<>Waiting for family: {pair.missing.name ?? pair.missing.person_id} <Badge tone="warn">{pair.missing.cluster_id}</Badge></>}>
      {ok ? <p>Handover confirmed. Phir milenge!</p> : (
        <>
          <p>The family got a 4-digit code on Telegram / their status page. Ask them to say it. Don't tell them the code.</p>
          <div className="row">
            <input className="code" value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, "").slice(0, 4))} inputMode="numeric" placeholder="0000" aria-label="Pickup code" />
            <button className="big ok" disabled={code.length !== 4} onClick={confirm}>Confirm handover</button>
          </div>
          <ErrorBox error={err} />
        </>
      )}
    </Card>
  );
}

function Escalated({ pair, onDone }: { pair: Pair & { restart_approvals?: number; locked?: boolean }; onDone: () => void }) {
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  async function restart() {
    setErr(null);
    try {
      const r = await api<{ status: string; needs?: string }>("POST", `/pairs/${pair.pair_id}/restart`);
      if (r.needs) setMsg(`Agreed. ${r.needs}`);
      else { setMsg("New pickup code sent to the family."); setTimeout(onDone, 1200); }
    } catch (e) { setErr(errMsg(e)); }
  }
  return (
    <Card tone="bad" title={<>Handover escalated: {pair.missing.name ?? pair.missing.person_id} <Badge tone="bad">{pair.missing.cluster_id}</Badge></>}>
      <p>{pair.locked ? "Three wrong pickup codes were entered." : "The family did not come in time."} The control room was told.
        Keep the person safe at the desk. When the family is here or reachable, send a fresh code.</p>
      {(pair.restart_approvals ?? 0) > 0 && !msg && <p className="muted">{pair.restart_approvals} volunteer agreed; a minor needs two different volunteers.</p>}
      {msg ? <p>{msg}</p> : <button className="big" onClick={restart}>Send a new pickup code</button>}
      <ErrorBox error={err} />
    </Card>
  );
}

function LeadCard({ lead, onDone }: { lead: Lead; onDone: () => void }) {
  return (
    <Card tone="warn" title={<>📢 Tower {lead.tower_id} announced {lead.person_name ?? "a family member"}</>}>
      <p>Family {lead.cluster_id}{lead.camp != null ? ` · camp ${lead.camp}` : ""}. The family's status page was alerted.
        Call camp {lead.camp ?? "?"} on the radio; the match itself is confirmed there, at the desk.</p>
      <button onClick={() => api("POST", `/leads/${lead.lead_id}/ack`).then(onDone)}>Done</button>
    </Card>
  );
}
