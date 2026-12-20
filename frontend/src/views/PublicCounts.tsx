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
  if (!c) return <main className="board-page"><p className="muted">Loading…</p></main>;
  return (
    <main className="board-page">
      <h1>Phir Milenge</h1>
      <div className="board-grid">
        <div className="board-stat"><span>Reported</span><strong>{c.reported}</strong></div>
        <div className="board-stat"><span>Matched</span><strong>{c.matched}</strong></div>
        <div className="board-stat ok"><span>Reunited</span><strong>{c.reunited}</strong></div>
        <div className="board-stat warn"><span>Waiting</span><strong>{c.waiting}</strong></div>
      </div>
      <p><a href="/exit">Which exit gate should I use? →</a></p>
      <p className="muted">All photos and records are deleted after {c.retention_days} days.</p>
    </main>
  );
}
