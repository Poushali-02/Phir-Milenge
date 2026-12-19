import { useState } from "react";
import { mockSignIn, signIn, type Role, type User } from "../auth";
import { config } from "../config";
import { Card, ErrorBox, errMsg } from "../components/ui";
import { resetMock } from "../mock";

export function Login({ onSignedIn }: { onSignedIn: (u: User) => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [newPw, setNewPw] = useState<((pw: string) => Promise<User>) | null>(null);
  const [pw2, setPw2] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  if (config.mock) {
    const as = (role: Role, desk: string, name: string) => onSignedIn(mockSignIn(role, desk, name));
    return (
      <Card title="Mock mode: pick a volunteer">
        <p className="muted">No AWS. Data is kept in this browser only.</p>
        <div className="stack">
          <button className="big" onClick={() => as("desk", "desk-A", "alice")}>Alice · desk volunteer · Desk A</button>
          <button className="big" onClick={() => as("desk", "desk-A", "arjun")}>Arjun · desk volunteer · Desk A</button>
          <button className="big" onClick={() => as("desk", "desk-B", "bina")}>Bina · desk volunteer · Desk B</button>
          <button className="big" onClick={() => as("field", "desk-A", "fiona")}>Fiona · field volunteer · Desk A</button>
          <button className="big" onClick={() => as("admin", "desk-A", "ravi")}>Ravi · control room admin</button>
        </div>
        <p className="muted">Demo family: CLUSTER-905, status page <a href="/status/905a905a905a905a905a905a" target="_blank">/status/905a…</a>,
          Munni's band <code>QR-11111111-2222-4333-8444-555555555555</code>.{" "}
          <button className="link" onClick={() => { resetMock(); location.reload(); }}>Reset demo data</button></p>
        <p className="muted">Public pages: <a href="/exit">nearest exit gate</a> · <a href="/board">counts</a></p>
      </Card>
    );
  }

  async function go() {
    setBusy(true); setErr(null);
    try {
      if (newPw) return onSignedIn(await newPw(pw2));
      const r = await signIn(email, password);
      if ("user" in r) onSignedIn(r.user);
      else setNewPw(() => r.newPasswordRequired);
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  }

  return (
    <Card title="Volunteer sign-in">
      {!newPw ? (
        <>
          <label>Email<input type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} /></label>
          <label>Password<input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} /></label>
        </>
      ) : (
        <label>Choose a new password (10+ characters)
          <input type="password" autoComplete="new-password" value={pw2} onChange={(e) => setPw2(e.target.value)} />
        </label>
      )}
      <ErrorBox error={err} />
      <button className="big ok" disabled={busy} onClick={go}>{busy ? "…" : newPw ? "Set password" : "Sign in"}</button>
      <p className="muted">Accounts are created by the control room. Families don't need to sign in.</p>
    </Card>
  );
}
