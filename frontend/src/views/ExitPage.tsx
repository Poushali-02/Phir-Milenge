import { useEffect, useState } from "react";
import { api } from "../api";
import { Card, ErrorBox } from "../components/ui";
import { MapLegend } from "../map/DrawnMap";
import { MelaMap } from "../map/MelaMap";
import type { GateStatus } from "../map/types";
import { GATES, ZONES, nearestZone } from "../zones";

type Exit = { gate: string | null; walk_min?: number; hint: string; status: GateStatus; assigned: boolean;
  route?: [number, number][]; via?: string[]; detour?: string;
  alternative?: { gate: string; walk_min: number; status: GateStatus } };
type Exits = { updates_channel?: string | null; checkpoints?: Record<string, { status: "open" | "blocked" }>;
  gates: Record<string, { name: string; status: GateStatus; note: string; lat?: number; lng?: number }>; zones: Record<string, { name: string; exit: Exit | null }> };

const CACHE = "pm-exits";
const FAR_M = 2500;

/** Public, no login: "which exit gate should I use?" Location is used on the phone only. */
export function ExitPage() {
  const [data, setData] = useState<Exits | null>(() => {
    const c = localStorage.getItem(CACHE);
    return c ? (JSON.parse(c) as Exits) : null;
  });
  const [stale, setStale] = useState(false);
  const [zone, setZone] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);

  useEffect(() => {
    const load = () => api<Exits>("GET", "/public/exits", undefined, false)
      .then((d) => { setData(d); setStale(false); localStorage.setItem(CACHE, JSON.stringify(d)); })
      .catch(() => setStale(true));
    load();
    const t = setInterval(load, 30000);
    return () => clearInterval(t);
  }, []);

  function locate() {
    setMsg("Finding the nearest tower…");
    if (!navigator.geolocation) { setMsg("This phone can't share location. Pick your tower below."); return; }
    navigator.geolocation.getCurrentPosition(
      (p) => {
        const n = nearestZone({ lat: p.coords.latitude, lng: p.coords.longitude });
        if (n.metres > FAR_M) { setMsg("You seem to be outside the mela area. Pick the tower you are near."); return; }
        setZone(n.zone); setMsg(null);
      },
      () => setMsg("Location not available. Pick the tower you are near (the number is painted on the loudspeaker pole)."),
      { enableHighAccuracy: true, timeout: 10000, maximumAge: 60000 },
    );
  }

  const exit = zone && data ? data.zones[zone]?.exit : null;
  const gateName = (g: string | null | undefined) => (g ? data?.gates[g]?.name ?? GATES[g]?.name ?? g : "");
  return (
    <main className="wrap">
      <header><strong>Phir Milenge</strong> <span className="who">Exit gates</span></header>
      <h1>Nearest exit gate</h1>
      <p className="muted">সবচেয়ে কাছের বেরোনোর গেট · सबसे नज़दीकी निकास द्वार</p>
      {stale && <p className="error">{data ? "No network: showing the last gate information saved on this phone." : "No network and nothing saved yet. Ask a volunteer or follow the loudspeaker announcements."}</p>}

      <button className="big ok" onClick={locate}>📍 Use my location</button>
      <p className="muted">Your location stays on this phone. It is not sent or saved. On the map, 📍 shows where you are as you walk.</p>
      {msg && <p>{msg}</p>}

      <h2>Or pick the tower you are near</h2>
      <div className="tower-grid">
        {Object.entries(ZONES).map(([id, z]) => (
          <button key={id} className={zone === id ? "on" : ""} onClick={() => { setZone(id); setMsg(null); }}>{z.name}</button>
        ))}
      </div>

      {zone && data && (
        exit?.gate ? (
          <Card tone={exit.status === "open" ? "ok" : "warn"} title={<>Go to {gateName(exit.gate)}</>}>
            <p className="huge">{exit.walk_min} min walk</p>
            {exit.detour && <p><strong>🚧 {exit.detour}</strong></p>}
            <p>{exit.hint}</p>
            {exit.via?.length ? <p>Via: {exit.via.join(" → ")}. Follow the blue line on the map.</p> : <p>Follow the blue line on the map.</p>}
            {exit.status === "crowded" && <p><strong>This gate is crowded.</strong>{exit.alternative && <> {gateName(exit.alternative.gate)} is {exit.alternative.walk_min} min away.</>}</p>}
            {data.gates[exit.gate]?.note && <p className="muted">Control room: {data.gates[exit.gate].note}</p>}
            <a className="gmaps" href={`https://www.google.com/maps/dir/?api=1&destination=${GATES[exit.gate].lat},${GATES[exit.gate].lng}&travelmode=walking`}
              target="_blank" rel="noreferrer">Open in Google Maps ↗</a>
            <p className="muted small">Google Maps doesn't know the mela barricades or closed crossings. The blue line here does.</p>
          </Card>
        ) : <Card tone="bad"><p>{exit?.hint ?? "No exit information for this tower."}</p></Card>
      )}
      {data && <MelaMap height={340} layers={{ gates: Object.fromEntries(Object.entries(data.gates).map(([g, v]) => [g, v.status])), highlightZone: zone, highlightGate: exit?.gate ?? null, route: exit?.route ?? null,
        checkpoints: data.checkpoints ? Object.fromEntries(Object.entries(data.checkpoints).filter(([, v]) => v.status === "blocked").map(([k, v]) => [k, v.status])) : undefined }} />}
      <MapLegend />
      {data?.updates_channel && (
        <p><a href={`https://t.me/${data.updates_channel.slice(1)}`} target="_blank" rel="noreferrer">🔔 Live gate updates on Telegram: {data.updates_channel}</a></p>
      )}
      <ErrorBox error={null} />
      <p className="muted">Lost someone? Go to the nearest help desk (green lifebuoy on the map) or tell any volunteer.</p>
    </main>
  );
}
