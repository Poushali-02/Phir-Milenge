import { useRef, useState } from "react";
import { startRecording, type Recording } from "../media";

/**
 * Hard consent gate. The volunteer asks (script shown), records the answer,
 * plays it back, and ticks that the person clearly said yes. Only then does
 * onConsent fire. Nothing else on the screen is enabled before that.
 */
export function ConsentRecorder({ subject, onConsent }: { subject: string; onConsent: (r: Recording) => void }) {
  const [rec, setRec] = useState<Recording | null>(null);
  const [secs, setSecs] = useState(0);
  const [recording, setRecording] = useState(false);
  const [saidYes, setSaidYes] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const ctl = useRef<{ stop: () => void } | null>(null);

  async function start() {
    setErr(null);
    setRec(null);
    setSaidYes(false);
    try {
      setRecording(true);
      ctl.current = await startRecording(8, (r) => { setRec(r); setRecording(false); }, setSecs);
    } catch {
      setRecording(false);
      setErr("Microphone blocked. Allow microphone access to record consent.");
    }
  }

  return (
    <div className="consent">
      <p className="script">
        Ask {subject}: <em>"Kya hum aapki ek photo le sakte hain taaki aapke parivaar ko dhoondh sakein? Photo 7 din
        mein mita di jaayegi."</em> (May we take one photo to find your family? It is deleted in 7 days.)
      </p>
      {!recording ? (
        <button className="big" onClick={start}>{rec ? "Record again" : "● Record their answer"}</button>
      ) : (
        <button className="big danger" onClick={() => ctl.current?.stop()}>■ Stop ({secs}s)</button>
      )}
      {err && <p className="error">{err}</p>}
      {rec && (
        <>
          <audio controls src={rec.url} />
          <label className="check">
            <input type="checkbox" checked={saidYes} onChange={(e) => setSaidYes(e.target.checked)} />
            They clearly said <strong>yes</strong>
          </label>
          <button className="big ok" disabled={!saidYes} onClick={() => onConsent(rec)}>Consent recorded → continue</button>
          <p className="muted">If they said no or are unsure: stop here. Use the typed details only.</p>
        </>
      )}
    </div>
  );
}
