import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import type { User } from "../auth";
import { Badge, Card, ErrorBox, errMsg } from "../components/ui";

type DeskAlert = {
  alert_id: string; cluster_id: string; desk_id: string; description: string; name?: string; person_status: string;
  urgent: boolean; level: number; minutes_open: number; zones: string[]; searching: number; jobs: { place: string; status: string }[];
};
type Place = { id: string; kind: "zone" | "hotspot"; name: string; zone: string; on_duty: number };

const JOB_TONE: Record<string, "ok" | "warn" | "bad" | "info"> = { accepted: "info", offered: "warn", checked: "ok", found: "ok", uncovered: "bad", open: "warn" };

/** Desk / control room: how each search is going, and where nobody is on duty. */
export function Control({ user }: { user: User }) {
  const [alerts, setAlerts] = useState<DeskAlert[]>([]);
  const [places, setPlaces] = useState<Place[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(async () => {
    try {
      const [a, c] = await Promise.all([
        api<{ alerts: DeskAlert[] }>("GET", "/alerts/desk"),
        api<{ places: Place[] }>("GET", "/coverage"),
      ]);
      setAlerts(a.alerts); setPlaces(c.places); setErr(null);
    } catch (e) { setErr(errMsg(e)); }
  }, []);
  useEffect(() => { load(); const t = setInterval(load, 10000); return () => clearInterval(t); }, [load]);

  const empty = places.filter((p) => p.kind === "hotspot" && p.on_duty === 0);
  return (
    <>
      <h1>Searches <small>{user.role === "admin" ? "all desks" : `desk ${user.deskId}`}</small></h1>
      <ErrorBox error={err} />
      {alerts.length === 0 && <p className="muted">No open searches.</p>}
      {alerts.map((a) => (
        <Card key={a.alert_id} tone={a.searching === 0 ? "bad" : a.urgent ? "warn" : undefined}
          title={<>{a.name || a.description} {a.urgent && <Badge tone="bad">urgent</Badge>} <Badge>{a.cluster_id}</Badge></>}>
          <p>{a.description} · open {a.minutes_open} min · {a.person_status.replace("_", " ")}</p>
          <p>Reached: {a.zones.join(", ")} · <strong className={a.searching === 0 ? "bad" : ""}>{a.searching} searching</strong></p>
          {a.jobs.length > 0 && <p>{a.jobs.map((j) => <Badge key={j.place} tone={JOB_TONE[j.status]}>{j.place}: {j.status}</Badge>)}</p>}
        </Card>
      ))}
      <h2>Volunteers on duty</h2>
      {empty.length > 0 && <Card tone="bad"><p>Nobody at: {empty.map((p) => p.name).join(", ")}. Send someone or ask the stall owner / police post to call the desk.</p></Card>}
      <table className="coverage">
        <tbody>{places.map((p) => (
          <tr key={p.id} className={p.kind}>
            <td>{p.kind === "hotspot" ? "↳ " : ""}{p.name}</td>
            <td className={p.on_duty === 0 ? "bad" : ""}>{p.on_duty}</td>
          </tr>
        ))}</tbody>
      </table>
    </>
  );
}
