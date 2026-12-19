import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api";
import { Badge, Card, ErrorBox, errMsg } from "../components/ui";
import { PLACES } from "../zones";

type Duty = { location: string; zone: string; place: string; until: number };
type Alert = {
  alert_id: string; description: string; name?: string; age?: number | null; marks?: string; district?: string;
  last_seen: string; minutes_ago: number; urgent: boolean; level: number; searching: number; me_searching: boolean; has_photo: boolean;
};
type Job = { alert_id: string; hotspot: string; place: string; status: string; description: string; urgent: boolean; seconds_left: number | null };
type Mine = { duty: Duty | null; alerts: Alert[]; jobs: Job[] };

const LEVEL = ["", "last-seen zone", "+ neighbouring zones", "all zones"];

/** Field volunteers: say where you are, see who is missing near you, take hotspot checks. */
export function Search({ go }: { go: (p: string) => void }) {
  const [data, setData] = useState<Mine | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const seen = useRef<Set<string>>(new Set());
  const first = useRef(true);

  const load = useCallback(async () => {
    try {
      const d = await api<Mine>("GET", "/search");
      const fresh = [...d.alerts.map((a) => a.alert_id), ...d.jobs.filter((j) => j.status === "offered").map((j) => `${j.alert_id}/${j.hotspot}`)]
        .filter((k) => !seen.current.has(k));
      if (fresh.length && !first.current) navigator.vibrate?.([300, 100, 300]);
      fresh.forEach((k) => seen.current.add(k));
      first.current = false;
      setData(d); setErr(null);
    } catch (e) { setErr(errMsg(e)); }
  }, []);

  useEffect(() => { load(); const t = setInterval(load, 10000); return () => clearInterval(t); }, [load]);
  const [focus, setFocus] = useState<string | null>(() => sessionStorage.getItem("pm-focus-alert"));
  useEffect(() => {
    if (!focus || !data) return;
    sessionStorage.removeItem("pm-focus-alert");
    document.getElementById(`alert-${focus}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
    const t = setTimeout(() => setFocus(null), 4000);
    return () => clearTimeout(t);
  }, [focus, data]);

  if (!data) return <><h1>Active searches</h1><ErrorBox error={err} /><p className="muted">Loading…</p></>;
  return (
    <>
      <h1>Active searches</h1>
      <DutyPicker duty={data.duty} onChange={load} />
      <ErrorBox error={err} />
      {data.duty && data.jobs.map((j) => <JobCard key={`${j.alert_id}/${j.hotspot}`} job={j} onDone={load} go={go} />)}
      {data.duty && data.alerts.length === 0 && <p className="muted">Nobody reported missing near {data.duty.place}. Refreshes every 10 s.</p>}
      {data.duty && data.alerts.map((a) => <AlertCard key={a.alert_id} alert={a} onDone={load} go={go} focused={focus === a.alert_id} />)}
    </>
  );
}

function DutyPicker({ duty, onChange }: { duty: Duty | null; onChange: () => void }) {
  const [loc, setLoc] = useState(duty?.location ?? "");
  const [err, setErr] = useState<string | null>(null);
  async function save(location: string | null) {
    setErr(null);
    try { await api("POST", "/duty", { location }); onChange(); } catch (e) { setErr(errMsg(e)); }
  }
  return (
    <Card title={duty ? <>On duty at {duty.place} <Badge tone="ok">until {new Date(duty.until * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</Badge></> : "Where are you right now?"}
      tone={duty ? "ok" : "warn"}>
      {!duty && <p>Check in to see missing people near you. You only see alerts for your zone, and only while on duty.</p>}
      <div className="row">
        <select value={loc} onChange={(e) => setLoc(e.target.value)} aria-label="Zone or hotspot">
          <option value="">Choose zone or hotspot…</option>
          {PLACES.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
        </select>
        <button className="big ok" disabled={!loc || loc === duty?.location} onClick={() => save(loc)}>{duty ? "Move here" : "Check in"}</button>
        {duty && <button onClick={() => { setLoc(""); save(null); }}>Off duty</button>}
      </div>
      <ErrorBox error={err} />
    </Card>
  );
}

function JobCard({ job, onDone, go }: { job: Job; onDone: () => void; go: (p: string) => void }) {
  const [err, setErr] = useState<string | null>(null);
  async function act(action: string) {
    setErr(null);
    try {
      await api("POST", `/alerts/${job.alert_id}/jobs/${job.hotspot}`, { action });
      onDone();
    } catch (e) { setErr(errMsg(e)); }
  }
  async function found() {
    try {
      const r = await api<{ alert_id: string; prefill: Record<string, unknown> }>("POST", `/alerts/${job.alert_id}/found`);
      sessionStorage.setItem("pm-found-prefill", JSON.stringify(r));
      go("/found");
    } catch (e) { setErr(errMsg(e)); }
  }
  const offered = job.status === "offered";
  return (
    <Card tone="warn" title={<>📍 Check {job.place} {job.urgent && <Badge tone="bad">urgent</Badge>}</>}>
      <p>Look for: <strong>{job.description}</strong></p>
      {offered ? (
        <>
          <p className="muted">You are the nearest free volunteer. {job.seconds_left != null && `Offer passes to the next volunteer in ${job.seconds_left}s.`}</p>
          <div className="row">
            <button className="big ok" onClick={() => act("accept")}>I'll go</button>
            <button className="big" onClick={() => act("decline")}>Can't now</button>
          </div>
        </>
      ) : (
        <div className="row">
          <button className="big ok" onClick={found}>Found them</button>
          <button className="big" onClick={() => act("checked")}>Checked, not there</button>
        </div>
      )}
      <ErrorBox error={err} />
    </Card>
  );
}

function AlertCard({ alert: a, onDone, go, focused }: { alert: Alert; onDone: () => void; go: (p: string) => void; focused?: boolean }) {
  const [photo, setPhoto] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  async function call(fn: () => Promise<void>) { setErr(null); try { await fn(); } catch (e) { setErr(errMsg(e)); } }
  const join = () => call(async () => { await api("POST", `/alerts/${a.alert_id}/join`); onDone(); });
  const leave = () => call(async () => { await api("POST", `/alerts/${a.alert_id}/leave`); setPhoto(null); onDone(); });
  const showPhoto = () => call(async () => { setPhoto((await api<{ photo_url: string }>("GET", `/alerts/${a.alert_id}/photo`)).photo_url); });
  const found = () => call(async () => {
    const r = await api<{ alert_id: string; prefill: Record<string, unknown> }>("POST", `/alerts/${a.alert_id}/found`);
    sessionStorage.setItem("pm-found-prefill", JSON.stringify(r));
    go("/found");
  });
  return (
    <div id={`alert-${a.alert_id}`} className={focused ? "focus-wrap" : undefined}>
    <Card tone={a.urgent ? "bad" : undefined} title={<>{a.name || a.description} {a.urgent && <Badge tone="bad">urgent</Badge>}</>}>
      <p><strong>{a.description}</strong></p>
      <p className="muted">Last seen {a.last_seen}, about {a.minutes_ago} min ago · alert reaches {LEVEL[a.level]} · {a.searching} searching</p>
      {photo && <img className="preview" src={photo} alt="" />}
      <div className="row">
        {a.me_searching
          ? <><button className="big ok" onClick={found}>Found them</button><button onClick={leave}>Stop searching</button></>
          : <button className="big" onClick={join}>I'm searching</button>}
        {a.me_searching && a.has_photo && !photo && <button onClick={showPhoto}>Show photo (2 min)</button>}
      </div>
      {!a.has_photo && <p className="muted">No photo shared by the family.</p>}
      <ErrorBox error={err} />
    </Card>
    </div>
  );
}
