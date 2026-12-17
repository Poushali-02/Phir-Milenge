import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { config } from "../config";
import { mockOutbox } from "../mock";

type Member = { name: string; status: string; label: string };
type Status = { cluster_id: string; status: string; members: Member[] };

// Family Status Link: no login, no app. Big text; buzzes and keeps the screen on when news arrives.
export function StatusPage({ token }: { token: string }) {
  const [status, setStatus] = useState<Status | null>(null);
  const [alert, setAlert] = useState<string | null>(null);
  const [expired, setExpired] = useState(false);
  const since = useRef(Date.now());

  useEffect(() => {
    const load = () => api<Status>("GET", `/public/status/${token}`, undefined, false).then(setStatus).catch(() => setExpired(true));
    const news = (text: string) => {
      setAlert(text);
      navigator.vibrate?.([400, 200, 400, 200, 800]);
      load();
    };
    load();
    let wake: { release: () => Promise<void> } | null = null;
    (navigator as Navigator & { wakeLock?: { request: (t: string) => Promise<typeof wake> } }).wakeLock
      ?.request("screen").then((w) => (wake = w)).catch(() => {});

    if (config.mock) {
      since.current = Date.now() - 60_000; // show the last minute's messages on open
      const t = setInterval(() => {
        const msgs = mockOutbox(token, since.current);
        if (msgs.length) { since.current = msgs.at(-1)!.ts; news(msgs.at(-1)!.text); }
      }, 1500);
      return () => { clearInterval(t); wake?.release(); };
    }
    let ws: WebSocket | null = null;
    let retry = 0;
    let closed = false;
    const connect = () => {
      ws = new WebSocket(`${config.wsUrl}?token=${encodeURIComponent(token)}`);
      ws.onmessage = (e) => news(JSON.parse(e.data).text);
      ws.onopen = () => { retry = 0; };
      ws.onclose = () => { if (!closed) setTimeout(connect, Math.min(30_000, 1000 * 2 ** retry++)); };
    };
    connect();
    const poll = setInterval(load, 30_000); // in case the socket is down in a crowd
    return () => { closed = true; ws?.close(); clearInterval(poll); wake?.release(); };
  }, [token]);

  if (expired) return <main className="status-page"><h1>This link has expired.</h1><p>Records are deleted after 7 days. Ask any help desk.</p></main>;
  return (
    <main className="status-page">
      {alert && <div role="alert" className="status-alert">{alert}</div>}
      <h1>{status?.cluster_id ?? "…"}</h1>
      <ul>
        {status?.members.map((m, i) => (
          <li key={i} className={`st-${m.status}`}><strong>{m.name}</strong><span>{m.label}</span></li>
        ))}
      </ul>
      <p className="muted">Keep this page open. Your phone will buzz when there is news.</p>
    </main>
  );
}
