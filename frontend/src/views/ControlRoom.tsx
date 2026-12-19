import { useEffect, useState } from "react";
import { api } from "../api";
import { Badge, Card, ErrorBox, errMsg } from "../components/ui";

type RecordItem = {
  cluster_id: string;
  person_id: string;
  name: string;
  age: number | null;
  gender: string;
  district: string;
  marks: string;
  status: string;
  desk_id: string;
  anchor_contact: string;
  anchor_linked: boolean;
  created_by: string;
  found_at_desk: string;
  found_by: string;
  created_at: number;
};

const STATUS_META: Record<string, { label: string; tone: "bad" | "warn" | "ok" }> = {
  missing: { label: "Not Found", tone: "bad" },
  found_unverified: { label: "Possible Match", tone: "warn" },
  handover_pending: { label: "Found (Handover)", tone: "warn" },
  reunited: { label: "Reunited", tone: "ok" },
};

export function ControlRoom() {
  const [records, setRecords] = useState<RecordItem[]>([]);
  const [filter, setFilter] = useState<string>("all");
  const [query, setQuery] = useState("");
  const [err, setErr] = useState<string | null>(null);

  const load = () =>
    api<{ records: RecordItem[] }>("GET", "/control-room/records")
      .then((d) => setRecords(d.records))
      .catch((e) => setErr(errMsg(e)));

  useEffect(() => { load(); }, []);

  const q = query.trim().toLowerCase();
  const shown = records.filter((r) => {
    if (filter !== "all" && r.status !== filter) return false;
    if (!q) return true;
    return [r.name, r.cluster_id, r.anchor_contact, r.district, r.desk_id, r.created_by, r.found_by]
      .some((v) => (v || "").toLowerCase().includes(q));
  });

  const counts = {
    missing: records.filter((r) => r.status === "missing").length,
    matching: records.filter((r) => r.status === "found_unverified" || r.status === "handover_pending").length,
    reunited: records.filter((r) => r.status === "reunited").length,
  };

  return (
    <>
      <h1>Control room records</h1>
      <ErrorBox error={err} />
      <div className="kpi-grid">
        <Card title="Not Found"><strong>{counts.missing}</strong></Card>
        <Card title="Found / Checking"><strong>{counts.matching}</strong></Card>
        <Card title="Reunited"><strong>{counts.reunited}</strong></Card>
      </div>
      <Card title="All missing-person records">
        <div className="row">
          <input
            placeholder="Search name, ticket, phone, volunteer…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <select value={filter} onChange={(e) => setFilter(e.target.value)}>
            <option value="all">All statuses ({records.length})</option>
            <option value="missing">Not Found</option>
            <option value="found_unverified">Possible Match</option>
            <option value="handover_pending">Found (Handover)</option>
            <option value="reunited">Reunited</option>
          </select>
          <button onClick={load}>Refresh</button>
        </div>
        {shown.length === 0 ? <p className="muted">No matching records.</p> : (
          <div className="table-wrap">
          <table className="records-table">
            <thead>
              <tr>
                <th>Person</th>
                <th>Status</th>
                <th>Ticket &amp; Desk</th>
                <th>Family Contact</th>
                <th>Volunteers</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((r) => {
                const st = STATUS_META[r.status] ?? { label: r.status, tone: "warn" as const };
                return (
                  <tr key={`${r.cluster_id}/${r.person_id}`}>
                    <td data-label="Person">
                      <strong>{r.name}</strong>{r.age != null ? ` (${r.age})` : ""}{r.gender ? ` · ${r.gender}` : ""}
                      <br /><small className="muted">{[r.district, r.marks].filter(Boolean).join(" · ") || "—"}</small>
                    </td>
                    <td data-label="Status"><Badge tone={st.tone}>{st.label}</Badge></td>
                    <td data-label="Ticket & Desk">
                      <strong>{r.cluster_id}</strong><br />
                      <small className="muted">{r.desk_id}</small>
                    </td>
                    <td data-label="Family Contact">
                      {r.anchor_contact || "—"}
                      {r.anchor_linked && <><br /><small className="muted">Telegram linked</small></>}
                    </td>
                    <td data-label="Volunteers">
                      <small>Reported: {r.created_by || "—"}</small>
                      {(r.found_by || r.found_at_desk) && (
                        <><br /><small>Found: {r.found_by || "—"} ({r.found_at_desk || r.desk_id})</small></>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          </div>
        )}
      </Card>
    </>
  );
}
