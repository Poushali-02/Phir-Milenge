import { useEffect, useState } from "react";
import { api } from "../api";
import { Badge, Card, ErrorBox, errMsg } from "../components/ui";

type Audit = {
  chain: { ok: boolean; length: number; first_bad_seq: number | null; reason: string };
  entries: { seq: number; ts: number; actor: string; action: string; target: string; hash: string }[];
  s3_lifecycle: { id: string; days: number; status: string }[] | string;
  dynamodb_ttl: { status: string; attribute: string };
};
type DenyResult = { results: { test: string; action: string; decision: string; policy: string[] }[] };

export function Privacy() {
  const [audit, setAudit] = useState<Audit | null>(null);
  const [deny, setDeny] = useState<DenyResult | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const load = () => api<Audit>("GET", "/privacy/audit").then(setAudit).catch((e) => setErr(errMsg(e)));
  useEffect(() => { load(); }, []);

  async function runDeny() {
    setErr(null);
    try { setDeny(await api<DenyResult>("POST", "/privacy/deny-test")); load(); } catch (e) { setErr(errMsg(e)); }
  }

  return (
    <>
      <h1>Privacy &amp; audit</h1>
      <ErrorBox error={err} />
      <Card title="Live Cedar deny test">
        <p>Asks the real policy engine, as you, to do what nobody may do.</p>
        <button className="big" onClick={runDeny}>Run deny test</button>
        {deny && (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Attempt</th><th>Decision</th></tr></thead>
              <tbody>{deny.results.map((r) => (
                <tr key={r.action}><td>{r.test}</td><td><Badge tone={r.decision === "DENY" ? "ok" : "bad"}>{r.decision}</Badge></td></tr>
              ))}</tbody>
            </table>
          </div>
        )}
      </Card>
      {audit && (
        <>
          <Card title="Retention" tone="ok">
            <p>S3 lifecycle: {typeof audit.s3_lifecycle === "string" ? audit.s3_lifecycle :
              audit.s3_lifecycle.map((r) => `${r.id}: delete after ${r.days} days (${r.status})`).join("; ")}</p>
            <p>DynamoDB TTL on <code>{audit.dynamodb_ttl.attribute}</code>: {audit.dynamodb_ttl.status}</p>
            <p>Face vectors: removed when the record expires, plus a daily sweep.</p>
          </Card>
          <Card title={<>Audit chain {audit.chain.ok ? <Badge tone="ok">intact · {audit.chain.length} entries</Badge> :
            <Badge tone="bad">BROKEN at #{audit.chain.first_bad_seq}: {audit.chain.reason}</Badge>}</>}>
            <table className="audit">
              <thead><tr><th>#</th><th>Time</th><th>Who</th><th>Action</th><th>Target</th><th>Hash</th></tr></thead>
              <tbody>{[...audit.entries].reverse().map((e) => (
                <tr key={e.seq}><td>{e.seq}</td><td>{new Date(e.ts * 1000).toLocaleTimeString()}</td>
                  <td>{e.actor.slice(0, 10)}</td><td>{e.action}</td><td>{e.target}</td><td><code>{e.hash.slice(0, 10)}…</code></td></tr>
              ))}</tbody>
            </table>
          </Card>
        </>
      )}
    </>
  );
}
