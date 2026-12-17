import jsQR from "jsqr";
import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { Card, ErrorBox, errMsg } from "../components/ui";
import { openCamera, stopStream } from "../media";

type ScanResult = { cluster_id: string; pair_id?: string; already?: string; person: { name?: string; age?: number; marks?: string }; next?: string };

export function QrScanner({ go }: { go: (path: string) => void }) {
  const video = useRef<HTMLVideoElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [scanning, setScanning] = useState(true);
  const [manual, setManual] = useState("");
  const [result, setResult] = useState<ScanResult | null>(null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (!scanning) return;
    let stream: MediaStream | null = null;
    let raf = 0;
    let done = false;
    openCamera(video.current!).then((s) => {
      stream = s;
      const tick = () => {
        const v = video.current, c = canvas.current;
        if (!v || !c || done) return;
        if (v.readyState >= 2) {
          c.width = v.videoWidth; c.height = v.videoHeight;
          const ctx = c.getContext("2d", { willReadFrequently: true })!;
          ctx.drawImage(v, 0, 0);
          const hit = jsQR(ctx.getImageData(0, 0, c.width, c.height).data, c.width, c.height);
          if (hit?.data) { done = true; navigator.vibrate?.(100); submit(hit.data); return; }
        }
        raf = requestAnimationFrame(tick);
      };
      tick();
    }).catch(() => setErr("Camera blocked. Allow camera access, or type the band code below."));
    return () => { done = true; cancelAnimationFrame(raf); stopStream(stream); };
  }, [scanning]);

  async function submit(token: string) {
    setScanning(false);
    setErr(null);
    try {
      setResult(await api<ScanResult>("POST", "/qr/scan", { qr_token: token.trim() }));
    } catch (e) {
      setErr(errMsg(e));
    }
  }

  return (
    <>
      <h1>Scan band</h1>
      {scanning && (
        <Card>
          <div className="scanner"><video ref={video} muted playsInline /><div className="frame" /></div>
          <canvas ref={canvas} hidden />
          <p className="muted">Point at the QR on the wristband.</p>
        </Card>
      )}
      <ErrorBox error={err} />
      {result && (
        <Card tone="ok" title={result.already ? "Already being handled" : "Family found ✓"}>
          <p className="huge">{result.person.name ?? "—"}{result.person.age ? `, ${result.person.age}` : ""}</p>
          {result.person.marks && <p>Marks: {result.person.marks}</p>}
          <p>Check this matches the person in front of you.</p>
          {result.already ? <p>Status: {result.already.replace("_", " ")}</p> : <p>{result.next}</p>}
        </Card>
      )}
      {err?.includes("not registered") && <button className="big" onClick={() => go("/found")}>Go to found intake</button>}
      {!scanning && <button className="big" onClick={() => { setResult(null); setErr(null); setScanning(true); }}>Scan another</button>}
      <Card title="Band damaged?">
        <div className="row">
          <input value={manual} onChange={(e) => setManual(e.target.value)} placeholder="QR-xxxxxxxx-…" />
          <button disabled={!manual.startsWith("QR-")} onClick={() => submit(manual)}>Look up</button>
        </div>
      </Card>
    </>
  );
}
