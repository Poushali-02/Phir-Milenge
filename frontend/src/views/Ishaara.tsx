import { useRef, useState } from "react";
import { api } from "../api";
import { config } from "../config";
import { Badge, Card, ErrorBox, errMsg } from "../components/ui";

type Decision = { kind: "confirmed" | "possible"; message: string };
type Lang = "bn-IN" | "hi-IN" | "en-IN";
type Line = { at: string; text: string; decisions: Decision[] };

/**
 * Ishaara: hold the phone near a loudspeaker tower. Final transcript segments go to
 * the repeat-voting parser; only two clear repeats within 90 s alert a family.
 */
export function Ishaara() {
  const [tower, setTower] = useState(localStorage.getItem("pm-tower") ?? "");
  // Per phone: a tower near Bengal-side camps mostly announces in Bengali.
  const [lang, setLang] = useState<Lang>((localStorage.getItem("pm-lang") as Lang) ?? "bn-IN");
  const [live, setLive] = useState(false);
  const [partial, setPartial] = useState("");
  const [lines, setLines] = useState<Line[]>([]);
  const [typed, setTyped] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const ctl = useRef<{ stop: () => Promise<void> } | null>(null);

  async function send(text: string) {
    const at = new Date().toLocaleTimeString();
    try {
      const r = await api<{ decisions: Decision[] }>("POST", "/ishaara/segments", { tower_id: tower, text, ts: Date.now() / 1000 });
      if (r.decisions.length) navigator.vibrate?.(200);
      setLines((ls) => [{ at, text, decisions: r.decisions }, ...ls].slice(0, 30));
    } catch (e) { setErr(errMsg(e)); }
  }

  async function start() {
    setErr(null);
    localStorage.setItem("pm-tower", tower);
    localStorage.setItem("pm-lang", lang);
    try {
      // Loaded on demand: the Transcribe SDK is most of the bundle, and most volunteers never open this screen.
      const { startListening } = await import("../transcribe");
      ctl.current = await startListening(lang, (s) => {
        if (s.partial) setPartial(s.text);
        else { setPartial(""); send(s.text); }
      }, (e) => { setErr(`Transcribe stopped: ${e.message}`); setLive(false); });
      setLive(true);
    } catch (e) { setErr(errMsg(e)); }
  }

  async function stop() {
    await ctl.current?.stop();
    ctl.current = null;
    setLive(false);
    setPartial("");
  }

  return (
    <>
      <h1>Ishaara <small>tower listener</small></h1>
      <Card>
        <div className="grid">
          <label>Tower id<input value={tower} disabled={live} onChange={(e) => setTower(e.target.value.toUpperCase())} placeholder="T4" /></label>
          <label>Language<select value={lang} disabled={live} onChange={(e) => setLang(e.target.value as Lang)}>
            <option value="bn-IN">Bengali (bn-IN)</option><option value="hi-IN">Hindi (hi-IN)</option><option value="en-IN">English (en-IN)</option>
          </select></label>
        </div>
        {config.mock ? <p className="muted">Mock mode: no microphone streaming. Type announcements below in English letters (the real backend also reads Bengali and Hindi script).</p>
          : !live ? <button className="big" disabled={!tower} onClick={start}>🎙 Start listening</button>
          : <button className="big danger" onClick={stop}>■ Stop</button>}
        {live && <p className="live"><Badge tone="bad">● LIVE</Badge> {partial || "listening…"}</p>}
        <p className="muted">Keep the screen on, phone near the speaker. Pick the language the tower is announcing in; one language per phone.</p>
      </Card>
      <Card title="Type what you heard (fallback)">
        <div className="row">
          <input value={typed} onChange={(e) => setTyped(e.target.value)} placeholder="মেদিনীপুরের কমলা মন্ডল, ক্যাম্প ৩ / Medinipur ke Ramesh Mondal, camp 3…" />
          <button disabled={!tower || !typed.trim()} onClick={() => { send(typed.trim()); setTyped(""); }}>Send</button>
        </div>
      </Card>
      <ErrorBox error={err} />
      {lines.map((l, i) => (
        <Card key={i} tone={l.decisions.some((d) => d.kind === "confirmed") ? "ok" : l.decisions.length ? "warn" : undefined}>
          <small>{l.at}</small> {l.text}
          {l.decisions.map((d, j) => <p key={j}><Badge tone={d.kind === "confirmed" ? "ok" : "warn"}>{d.kind}</Badge> {d.message}</p>)}
        </Card>
      ))}
    </>
  );
}
