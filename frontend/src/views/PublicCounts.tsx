import { useEffect, useState } from "react";
import { api } from "../api";

type Counts = { reported: number; matched: number; reunited: number; waiting: number; retention_days: number };

// Public board: totals only. Zero photos, zero names.
export function PublicCounts() {
  const [c, setC] = useState<Counts | null>(null);
  useEffect(() => {
    const load = () => api<Counts>("GET", "/public/counts", undefined, false).then(setC).catch(() => {});
    load();
    const t = setInterval(load, 15000);
    return () => clearInterval(t);
  }, []);
  if (!c) return <p>Loading…</p>;
  return (
    <main style={{ fontSize: "2rem", padding: 16 }}>
      <p>Reported: {c.reported}</p>
      <p>Matched: {c.matched}</p>
      <p>Reunited: {c.reunited}</p>
      <p>Waiting: {c.waiting}</p>
      <p><a href="/exit">Which exit gate should I use? →</a></p>
      <small>All photos and records are deleted after {c.retention_days} days.</small>
    </main>
  );
}
