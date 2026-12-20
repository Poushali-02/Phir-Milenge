import { useState } from "react";
import { api, upload } from "../api";
import type { User } from "../auth";
import { Camera } from "../components/Camera";
import { ConsentRecorder } from "../components/ConsentRecorder";
import { QR } from "../components/QR";
import { Badge, Card, ErrorBox, errMsg } from "../components/ui";
import type { Recording } from "../media";
import { DISTRICTS } from "../districts";
import { ZONES } from "../zones";

type Member = {
  name: string; age: string; gender: string; marks: string; district: string; status: "missing" | "safe"; with_band: boolean;
  last_seen_zone: string; last_seen_minutes_ago: string; share_photo: boolean;
};
type Created = {
  cluster_id: string;
  deduplicated: boolean;
  nodes: { person_id: string; name: string; status: string; qr_token?: string }[];
  search_alerts?: string[];
  status_link: string;
  telegram_link: string | null;
};

const blank = (status: Member["status"]): Member => ({
  name: "", age: "", gender: "", marks: "", district: "", status, with_band: false, last_seen_zone: "", last_seen_minutes_ago: "", share_photo: false,
});

export function ClusterIntake({ user }: { user: User }) {
  const [mode, setMode] = useState<"preventive" | "reactive">("reactive");
  const [anchor, setAnchor] = useState("");
  const [members, setMembers] = useState<Member[]>([blank("safe"), blank("missing")]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [created, setCreated] = useState<Created | null>(null);

  const set = (i: number, patch: Partial<Member>) => setMembers((ms) => ms.map((m, j) => (j === i ? { ...m, ...patch } : m)));

  async function submit() {
    setErr(null);
    setBusy(true);
    try {
      const res = await api<Created>("POST", "/clusters", {
        mode,
        anchor_contact: anchor,
        members: members.filter((m) => m.name.trim()).map((m) => ({
          ...m, age: m.age ? Number(m.age) : null,
          last_seen_minutes_ago: m.last_seen_minutes_ago ? Number(m.last_seen_minutes_ago) : null,
        })),
      });
      setCreated(res);
    } catch (e) {
      setErr(errMsg(e));
    } finally {
      setBusy(false);
    }
  }

  if (created) return <IntakeResult created={created} onNew={() => { setCreated(null); setAnchor(""); setMembers([blank("safe"), blank("missing")]); }} />;

  const renderMemberHeader = (m: Member, i: number) => (
    <div className="member-header">
      <h2>Member {i + 1} {m.status === "missing" && <Badge tone="bad">missing</Badge>}</h2>
      {members.length > 1 && (
        <button type="button" className="link danger-text" onClick={() => setMembers((ms) => ms.filter((_, j) => j !== i))}>
          Remove
        </button>
      )}
    </div>
  );

  const renderMemberFields = (m: Member, i: number) => (
    <>
      <div className="grid cols-4">
        <label className="full">Name or description
          <input value={m.name} onChange={(e) => set(i, { name: e.target.value })} placeholder="Ramesh Mondal / elderly man" />
        </label>
        <label>Age
          <input value={m.age} onChange={(e) => set(i, { age: e.target.value.replace(/\D/g, "") })} inputMode="numeric" placeholder="e.g. 42" />
        </label>
        <label>Gender
          <select value={m.gender} onChange={(e) => set(i, { gender: e.target.value })}>
            <option value="">—</option><option value="f">Female</option><option value="m">Male</option><option value="x">Other</option>
          </select>
        </label>
        <label className="full">District
          <input list="districts" value={m.district} onChange={(e) => set(i, { district: e.target.value })} placeholder="Start typing…" />
        </label>
      </div>
      <label>Identifying marks / clothes
        <input value={m.marks} onChange={(e) => set(i, { marks: e.target.value })} placeholder="white shawl, walking stick" />
      </label>
      <div className="check-row">
        {mode === "reactive" && (
          <label className="check">
            <input type="checkbox" checked={m.status === "missing"} onChange={(e) => set(i, { status: e.target.checked ? "missing" : "safe" })} />
            Missing now
          </label>
        )}
        <label className="check">
          <input type="checkbox" checked={m.with_band} onChange={(e) => set(i, { with_band: e.target.checked })} />
          Give a QR band
        </label>
      </div>
      {m.status === "missing" && (
        <div className="grid">
          <label>Last seen near
            <select value={m.last_seen_zone} onChange={(e) => set(i, { last_seen_zone: e.target.value })}>
              <option value="">Don't know (alert every zone)</option>
              {Object.entries(ZONES).map(([id, z]) => <option key={id} value={id}>{z.name}</option>)}
            </select>
          </label>
          <label>How long ago (min)
            <input value={m.last_seen_minutes_ago} inputMode="numeric"
              onChange={(e) => set(i, { last_seen_minutes_ago: e.target.value.replace(/\D/g, "") })} />
          </label>
        </div>
      )}
      {m.status === "missing" && (
        <label className="check">
          <input type="checkbox" checked={m.share_photo} onChange={(e) => set(i, { share_photo: e.target.checked })} />
          Family agrees volunteers searching nearby may see the photo (shown 2 min at a time, never sent to Telegram)
        </label>
      )}
      {m.age !== "" && Number(m.age) < 18 && <p className="muted">Minor: any match will need two volunteers to approve.</p>}
    </>
  );

  const first = members[0];

  return (
    <>
      <h1>Family intake <small>desk {user.deskId}</small></h1>
      <datalist id="districts">{DISTRICTS.map((d) => <option key={d} value={d} />)}</datalist>

      <Card>
        <div className="seg">
          <button type="button" className={mode === "reactive" ? "on" : ""} onClick={() => setMode("reactive")}>
            Someone is lost now
          </button>
          <button type="button" className={mode === "preventive" ? "on" : ""} onClick={() => { setMode("preventive"); setMembers((ms) => ms.map((m) => ({ ...m, status: "safe" }))); }}>
            Register before separation
          </button>
        </div>
        <label>Anchor contact (phone, or camp + tent number)
          <input value={anchor} onChange={(e) => setAnchor(e.target.value)} inputMode="tel" placeholder="98300 12345" />
        </label>
        <p className="hint">Used only to stop duplicate tickets (stored hashed) and to reach the family.</p>

        {first && (
          <>
            <hr className="section-divider" />
            {renderMemberHeader(first, 0)}
            {renderMemberFields(first, 0)}
          </>
        )}
      </Card>

      {members.slice(1).map((m, idx) => {
        const i = idx + 1;
        return (
          <Card key={i}>
            {renderMemberHeader(m, i)}
            {renderMemberFields(m, i)}
          </Card>
        );
      })}
      <button type="button" className="add-member" onClick={() => setMembers((ms) => [...ms, blank(mode === "reactive" ? "missing" : "safe")])}>
        + Add member
      </button>
      <ErrorBox error={err} />
      <button type="button" className="big ok" disabled={busy || !anchor.trim() || !members.some((m) => m.name.trim())} onClick={submit}>
        {busy ? "Saving…" : "Create family ticket"}
      </button>
    </>
  );
}

function IntakeResult({ created, onNew }: { created: Created; onNew: () => void }) {
  const banded = created.nodes.filter((n) => n.qr_token);
  const missing = created.nodes.filter((n) => n.status === "missing");
  return (
    <>
      <h1>{created.cluster_id} {created.deduplicated && <Badge tone="warn">added to existing ticket</Badge>}</h1>
      <Card title="Give these to the family">
        <div className="qr-row">
          <QR text={created.status_link} label="Family status page (no login)" />
          {created.telegram_link && <QR text={created.telegram_link} label="Telegram alerts (scan once)" />}
        </div>
        <p className="muted">Write the ticket number <strong>{created.cluster_id}</strong> on their slip.</p>
      </Card>
      {banded.length > 0 && (
        <Card title="QR bands">
          <div className="bands print-area">
            {banded.map((n) => (
              <div className="band" key={n.person_id}>
                <QR text={n.qr_token!} size={140} />
                <div><strong>{n.name.split(" ")[0]}</strong><br />Phir Milenge<br /><small>Show to any volunteer</small></div>
              </div>
            ))}
          </div>
          <button onClick={() => window.print()}>Print bands</button>
          <p className="muted">The band holds a random token only. Scanning it needs a signed-in volunteer.</p>
        </Card>
      )}
      {missing.map((n) => <MissingPhoto key={n.person_id} clusterId={created.cluster_id} personId={n.person_id} name={n.name} />)}
      <button className="big" onClick={onNew}>New family</button>
    </>
  );
}

/** Optional photo of a missing person (from the family's phone or a fresh one), consent first. */
function MissingPhoto({ clusterId, personId, name }: { clusterId: string; personId: string; name: string }) {
  const [step, setStep] = useState<"idle" | "consent" | "photo" | "done">("idle");
  const [err, setErr] = useState<string | null>(null);
  const base = `/clusters/${clusterId}/nodes/${personId}`;

  async function saveConsent(r: Recording) {
    setErr(null);
    try {
      const u = await api<{ upload_url: string; key: string }>("POST", `${base}/photo`, { action: "consent-upload-url" });
      await upload(u.upload_url, r.blob, "audio/webm");
      await api("POST", `${base}/consent`, { said_yes: true, clip_key: u.key });
      setStep("photo");
    } catch (e) { setErr(errMsg(e)); }
  }

  async function savePhoto(b: Blob) {
    setErr(null);
    try {
      const u = await api<{ upload_url: string }>("POST", `${base}/photo`, { action: "upload-url" });
      await upload(u.upload_url, b, "image/jpeg");
      await api("POST", `${base}/photo`, { action: "index" });
      setStep("done");
    } catch (e) { setErr(errMsg(e)); }
  }

  return (
    <Card title={<>Photo of {name} <small>(optional, helps face matching)</small></>} tone={step === "done" ? "ok" : undefined}>
      {step === "idle" && <button onClick={() => setStep("consent")}>Add a photo</button>}
      {step === "consent" && <ConsentRecorder subject="the family member reporting" onConsent={saveConsent} />}
      {step === "photo" && <Camera onCapture={(b) => savePhoto(b)} />}
      {step === "done" && <p>Photo added. Only matches are shown to volunteers; nobody can browse faces.</p>}
      <ErrorBox error={err} />
    </Card>
  );
}
