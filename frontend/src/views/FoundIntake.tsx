import { useRef, useState } from "react";
import { api, upload } from "../api";
import { Camera } from "../components/Camera";
import { ConsentRecorder } from "../components/ConsentRecorder";
import { Card, ErrorBox, errMsg } from "../components/ui";
import { DISTRICTS } from "../districts";
import { startRecording, type Recording } from "../media";

type Url = { intake_id: string; upload_url: string; key: string };

/**
 * Found person without a band. Order is enforced here AND on the server:
 * consent clip first; the server refuses photo/voice upload URLs until it exists.
 */
type Prefill = { alert_id: string; prefill: { name?: string; age?: number | null; marks?: string; district?: string } };

function takePrefill(): Prefill | null {
  const raw = sessionStorage.getItem("pm-found-prefill");
  sessionStorage.removeItem("pm-found-prefill");
  return raw ? (JSON.parse(raw) as Prefill) : null;
}

export function FoundIntake() {
  const [fromAlert] = useState(takePrefill);
  const [intake, setIntake] = useState<string | null>(null);
  const [photo, setPhoto] = useState<string | null>(null);
  const [voice, setVoice] = useState<Recording | null>(null);
  const [recSecs, setRecSecs] = useState<number | null>(null);
  const [age, setAge] = useState(fromAlert?.prefill.age != null ? String(fromAlert.prefill.age) : "");
  const [marks, setMarks] = useState(fromAlert?.prefill.marks ?? "");
  const [name, setName] = useState(fromAlert?.prefill.name ?? "");
  const [district, setDistrict] = useState(fromAlert?.prefill.district ?? "");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const voiceCtl = useRef<{ stop: () => void } | null>(null);

  async function consent(r: Recording) {
    setErr(null);
    try {
      const u = await api<Url>("POST", "/found/upload-url", { kind: "consent" });
      await upload(u.upload_url, r.blob, "audio/webm");
      setIntake(u.intake_id);
    } catch (e) { setErr(errMsg(e)); }
  }

  async function savePhoto(b: Blob, url: string) {
    setErr(null);
    try {
      const u = await api<Url>("POST", "/found/upload-url", { kind: "photo", intake_id: intake });
      await upload(u.upload_url, b, "image/jpeg");
      setPhoto(url);
    } catch (e) { setErr(errMsg(e)); }
  }

  async function recordVoice() {
    setErr(null);
    try {
      voiceCtl.current = await startRecording(20, async (r) => {
        setRecSecs(null);
        try {
          const u = await api<Url>("POST", "/found/upload-url", { kind: "voice", intake_id: intake });
          await upload(u.upload_url, r.blob, "audio/webm");
          setVoice(r);
        } catch (e) { setErr(errMsg(e)); }
      }, setRecSecs);
      setRecSecs(0);
    } catch { setErr("Microphone blocked."); }
  }

  async function submit() {
    setBusy(true); setErr(null);
    try {
      const r = await api<{ found_id: string; next: string; pair_id?: string | null }>("POST", "/found", {
        intake_id: intake, said_yes: true, approx_age: age ? Number(age) : null, marks, name_heard: name, typed_district: district,
        ...(fromAlert ? { alert_id: fromAlert.alert_id } : {}),
      });
      setDone(r.pair_id ? `${r.found_id} saved and sent to the desk as a possible match for the search alert. Bring them to the desk.`
        : `${r.found_id} saved. ${r.next}`);
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  }

  if (done) return (
    <>
      <h1>Found intake</h1>
      <Card tone="ok"><p className="huge">✓ Sent</p><p>{done}</p><p>Keep the person with you at the camp desk.</p></Card>
      <button className="big" onClick={() => window.location.reload()}>Next person</button>
    </>
  );

  return (
    <>
      <h1>Found intake <small>no band</small></h1>
      {fromAlert && <Card tone="warn"><p>From search alert {fromAlert.alert_id}: details are filled in from the report. Check them against the person,
        record their consent, then send. The desk still checks the match.</p></Card>}
      <Card title="1. Spoken consent" tone={intake ? "ok" : undefined}>
        {intake ? <p>✓ Consent recorded</p> : <ConsentRecorder subject="the person" onConsent={consent} />}
      </Card>
      <fieldset disabled={!intake} className={intake ? "" : "locked"}>
        {!intake && <p className="locked-note">Locked until consent is recorded.</p>}
        <Card title="2. One photo" tone={photo ? "ok" : undefined}>
          {photo ? <><img className="preview" src={photo} alt="" /><button onClick={() => setPhoto(null)}>Retake</button></>
            : intake && <Camera onCapture={savePhoto} />}
        </Card>
        <Card title="3. Voice note: name and village (20 s)" tone={voice ? "ok" : undefined}>
          <p className="muted">Ask: "Aapka naam kya hai? Kaun se gaon, kaun se zila se hain?"</p>
          {recSecs === null
            ? <button className="big" onClick={recordVoice}>{voice ? "Record again" : "● Record"}</button>
            : <button className="big danger" onClick={() => voiceCtl.current?.stop()}>■ Stop ({20 - recSecs}s left)</button>}
          {voice && <audio controls src={voice.url} />}
        </Card>
        <Card title="4. What you can see / were told">
          <datalist id="districts-f">{DISTRICTS.map((d) => <option key={d} value={d} />)}</datalist>
          <div className="grid">
            <label>Name they said<input value={name} onChange={(e) => setName(e.target.value)} /></label>
            <label>Approx. age<input value={age} inputMode="numeric" onChange={(e) => setAge(e.target.value.replace(/\D/g, ""))} /></label>
            <label className="full">District (typed)<input list="districts-f" value={district} onChange={(e) => setDistrict(e.target.value)} /></label>
          </div>
          <label>Marks / clothes<input value={marks} onChange={(e) => setMarks(e.target.value)} /></label>
          <p className="muted">If they can't speak or the voice note fails, the typed details still go to matching.</p>
        </Card>
        <ErrorBox error={err} />
        <button className="big ok" disabled={!intake || busy || (!photo && !voice && !name && !district)} onClick={submit}>
          {busy ? "Sending…" : "Send for matching"}
        </button>
      </fieldset>
    </>
  );
}
