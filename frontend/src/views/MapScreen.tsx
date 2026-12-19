import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api";
import type { User } from "../auth";
import { Card, ErrorBox, errMsg } from "../components/ui";
import { MapLegend } from "../map/DrawnMap";
import { MelaMap } from "../map/MelaMap";
import { GATE_COLOR, type GateStatus } from "../map/types";
import { GATES, placeName } from "../zones";

type MapData = {
  places: { id: string; on_duty: number }[];
  searching_zones: Record<string, number>;
  gates: Record<string, { status: GateStatus; note: string; updated_at: number | null }>;
  my_location: string | null;
};

/** Staff map: where volunteers are checked in (counts, never GPS), open searches, gates, desks. */
export function MapScreen({ user }: { user: User }) {
  const [data, setData] = useState<MapData | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(async () => {
    try { setData(await api<MapData>("GET", "/map")); setErr(null); } catch (e) { setErr(errMsg(e)); }
  }, []);
  useEffect(() => { load(); const t = setInterval(load, 15000); return () => clearInterval(t); }, [load]);

  const layers = useMemo(() => data && ({
    counts: Object.fromEntries(data.places.map((p) => [p.id, p.on_duty])),
    searching: data.searching_zones,
    gates: Object.fromEntries(Object.entries(data.gates).map(([g, v]) => [g, v.status])),
    me: data.my_location,
  }), [data]);

  const empty = data?.places.filter((p) => p.on_duty === 0).length ?? 0;
  return (
    <>
      <h1>Map <small>dummy layout</small></h1>
      <ErrorBox error={err} />
      {data && layers ? (
        <>
          <MelaMap layers={layers} />
          <MapLegend counts />
          <p className="muted">
            {data.my_location ? `You: ${placeName(data.my_location)}. ` : "Check in on Active searches to mark where you are. "}
            Numbers are volunteers checked in at each place; {empty} places have nobody. Refreshes every 15 s.
          </p>
          <GateBoard gates={data.gates} admin={user.role === "admin"} onDone={load} />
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
