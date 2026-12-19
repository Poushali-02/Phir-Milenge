import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api";
import type { User } from "../auth";
import { Card, ErrorBox, errMsg } from "../components/ui";
import { MapLegend } from "../map/DrawnMap";
import { MelaMap, type PlaceExtra } from "../map/MelaMap";
import { GATE_COLOR, type GateStatus } from "../map/types";
import { CHECKPOINTS } from "../routes";
import { GATES, placeName, zoneOf } from "../zones";

type SAlert = { alert_id: string; name?: string; description: string; urgent: boolean; zone?: string; zones: string[]; me_searching: boolean };

type MapData = {
  places: { id: string; on_duty: number }[];
  searching_zones: Record<string, number>;
  gates: Record<string, { status: GateStatus; note: string; updated_at: number | null }>;
  checkpoints?: Record<string, { status: "open" | "blocked"; note: string; updated_at: number | null }>;
  my_location: string | null;
};

/** Staff map: where volunteers are checked in (counts, never GPS), open searches, gates, desks. */
export function MapScreen({ user, go }: { user: User; go: (p: string) => void }) {
  const [data, setData] = useState<MapData | null>(null);
  const [alerts, setAlerts] = useState<SAlert[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const field = user.role === "field" || user.role === "desk";
  const load = useCallback(async () => {
    try {
      setData(await api<MapData>("GET", "/map"));
      // Alerts this volunteer may see (Cedar: only those reaching their duty zone).
      if (field) setAlerts((await api<{ alerts: SAlert[] }>("GET", "/search")).alerts);
      setErr(null);
    } catch (e) { setErr(errMsg(e)); }
  }, [field]);

  const checkIn = useCallback(async (place: string) => {
    try { await api("POST", "/duty", { location: place }); await load(); } catch (e) { setErr(errMsg(e)); }
  }, [load]);

  const placeExtra = useCallback<PlaceExtra>((place) => {
    const zone = zoneOf(place);
    const here = alerts.filter((a) => a.zones.includes("ALL") || (zone && a.zones.includes(zone)));
    const n = zone ? data?.searching_zones[zone] ?? 0 : 0;
    const hidden = Math.max(0, n - here.length);
    if (!field) return n ? <p className="pop-alert">{n} open search{n === 1 ? "" : "es"} reach this zone. Details on Search status.</p> : null;
    return (
      <div className="pop-actions">
        {here.map((a) => (
          <div key={a.alert_id}>
            <p className="pop-alert"><strong>{a.name || a.description}</strong>{a.urgent ? " · urgent" : ""}{a.zone === zone ? " · last seen here" : ""}</p>
            <button onClick={() => { sessionStorage.setItem("pm-focus-alert", a.alert_id); go("/search"); }}>
              {a.me_searching ? "Open (you're searching)" : "Open alert"}
            </button>
          </div>
        ))}
        {hidden > 0 && <p className="pop-alert">{hidden} more search{hidden === 1 ? "" : "es"} here. Check in here to see {hidden === 1 ? "it" : "them"}.</p>}
        {data?.my_location === place
          ? <p className="pop-alert">You are checked in here.</p>
          : <button className="ok" onClick={() => checkIn(place)}>Check in here</button>}
      </div>
    );
  }, [alerts, data, field, go, checkIn]);
  useEffect(() => { load(); const t = setInterval(load, 15000); return () => clearInterval(t); }, [load]);

  const layers = useMemo(() => data && ({
    counts: Object.fromEntries(data.places.map((p) => [p.id, p.on_duty])),
    searching: data.searching_zones,
    gates: Object.fromEntries(Object.entries(data.gates).map(([g, v]) => [g, v.status])),
    me: data.my_location,
    checkpoints: Object.fromEntries(Object.entries(data.checkpoints ?? {}).map(([c, v]) => [c, v.status])),
  }), [data]);

  const empty = data?.places.filter((p) => p.on_duty === 0).length ?? 0;
  return (
    <>
      <h1>Map <small>dummy layout</small></h1>
      <ErrorBox error={err} />
      {data && layers ? (
        <>
          <MelaMap layers={layers} placeExtra={placeExtra} height={480} />
          <MapLegend counts />
          <p className="muted">
            {data.my_location ? `You: ${placeName(data.my_location)}. ` : field ? "Tap a tower or hotspot to check in there. " : ""}
            Tap a place for searches and check-in. 📍 button shows where you are (on this phone only). 
            Numbers are volunteers checked in at each place; {empty} places have nobody. Refreshes every 15 s.
          </p>
          <GateBoard gates={data.gates} admin={user.role === "admin"} onDone={load} />
          <CheckpointBoard cps={data.checkpoints ?? {}} admin={user.role === "admin"} onDone={load} />
        </>
      ) : !err && <p className="muted">Loading…</p>}
    </>
  );
}

function GateBoard({ gates, admin, onDone }: { gates: MapData["gates"]; admin: boolean; onDone: () => void }) {
  const [err, setErr] = useState<string | null>(null);
  async function set(id: string, status: GateStatus) {
    setErr(null);
    try { await api("POST", `/gates/${id}`, { status }); onDone(); } catch (e) { setErr(errMsg(e)); }
  }
  return (
    <Card title="Exit gates">
      {!admin && <p className="muted">The control room opens and closes gates. The public exit page (/exit) follows these.</p>}
      {Object.entries(GATES).map(([id, g]) => {
        const st = gates[id]?.status ?? "open";
        return (
          <div key={id} className="gate-row">
            <span className="gate-dot" style={{ background: GATE_COLOR[st] }} />
            <strong>{g.name}</strong> <span className="muted">{st}{gates[id]?.note ? ` · ${gates[id].note}` : ""}</span>
            {admin && (
              <span className="seg gate-seg">
                {(["open", "crowded", "closed"] as GateStatus[]).map((s) => (
                  <button key={s} className={st === s ? "on" : ""} onClick={() => set(id, s)}>{s}</button>
                ))}
              </span>
            )}
          </div>
        );
      })}
      <ErrorBox error={err} />
    </Card>
  );
}

function CheckpointBoard({ cps, admin, onDone }: { cps: NonNullable<MapData["checkpoints"]>; admin: boolean; onDone: () => void }) {
  const [err, setErr] = useState<string | null>(null);
  async function set(id: string, status: "open" | "blocked") {
    setErr(null);
    try { await api("POST", `/checkpoints/${id}`, { status }); onDone(); } catch (e) { setErr(errMsg(e)); }
  }
  return (
    <Card title="Crossings">
      <p className="muted">Block a crossing (crush, barricade) and every walking route goes round it.{admin ? "" : " The control room sets these."}</p>
      {Object.entries(CHECKPOINTS).map(([id, c]) => {
        const st = cps[id]?.status ?? "open";
        return (
          <div key={id} className="gate-row">
            <span className="gate-dot" style={{ background: st === "blocked" ? "#b3261e" : "#1d7a46" }} />
            <strong>{c.name}</strong> <span className="muted">{st}</span>
            {admin && (
              <span className="seg gate-seg">
                {(["open", "blocked"] as const).map((s) => (
                  <button key={s} className={st === s ? "on" : ""} onClick={() => set(id, s)}>{s}</button>
                ))}
              </span>
            )}
          </div>
        );
      })}
      <ErrorBox error={err} />
    </Card>
  );
}
