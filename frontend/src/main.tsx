import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { currentUser, signOut, type Role, type User } from "./auth";
import { config } from "./config";
import { ClusterIntake } from "./views/ClusterIntake";
import { Control } from "./views/Control";
import { ControlRoom } from "./views/ControlRoom";
import { ExitPage } from "./views/ExitPage";
import { FoundIntake } from "./views/FoundIntake";
import { Ishaara } from "./views/Ishaara";
import { Login } from "./views/Login";
import { MapScreen } from "./views/MapScreen";
import { Privacy } from "./views/Privacy";
import { PublicCounts } from "./views/PublicCounts";
import { QrScanner } from "./views/QrScanner";
import { Queue } from "./views/Queue";
import { Search } from "./views/Search";
import { StatusPage } from "./views/StatusPage";
import "./tw.css";
import "./styles.css";

type Screen = { path: string; label: string; roles: Role[]; render: (u: User, go: (p: string) => void) => JSX.Element };

const SCREENS: Screen[] = [
  { path: "/intake", label: "Family intake", roles: ["desk"], render: (u) => <ClusterIntake user={u} /> },
  { path: "/queue", label: "Verify", roles: ["desk"], render: (u) => <Queue user={u} /> },
  { path: "/search", label: "Active searches", roles: ["field", "desk"], render: (_, go) => <Search go={go} /> },
  { path: "/control", label: "Search status", roles: ["desk", "admin"], render: (u) => <Control user={u} /> },
  { path: "/map", label: "Map", roles: ["field", "desk", "admin"], render: (u, go) => <MapScreen user={u} go={go} /> },
  { path: "/scan", label: "Scan band", roles: ["field", "desk"], render: (_, go) => <QrScanner go={go} /> },
  { path: "/found", label: "Found person", roles: ["field", "desk"], render: () => <FoundIntake /> },
  { path: "/ishaara", label: "Ishaara", roles: ["field", "desk"], render: () => <Ishaara /> },
  { path: "/control-room", label: "Control room", roles: ["admin"], render: () => <ControlRoom /> },
  { path: "/privacy", label: "Privacy", roles: ["desk", "admin"], render: () => <Privacy /> },
];

function usePath(): [string, (p: string) => void] {
  const [path, setPath] = useState(location.pathname);
  useEffect(() => {
    const on = () => setPath(location.pathname);
    addEventListener("popstate", on);
    return () => removeEventListener("popstate", on);
  }, []);
  return [path, (p) => { history.pushState(null, "", p); setPath(p); scrollTo(0, 0); }];
}

function App() {
  const [path, go] = usePath();
  const [user, setUser] = useState<User | null | undefined>(undefined);
  useEffect(() => { currentUser().then(setUser); }, []);

  // Public, no login.
  const status = path.match(/^\/status\/([0-9a-f]+)$/);
  if (status) return <StatusPage token={status[1]} />;
  if (path === "/board") return <PublicCounts />;
  if (path === "/exit") return <ExitPage />;

  if (user === undefined) return <p className="muted pad">Loading…</p>;
  if (!user) return <main className="wrap"><Header /><Login onSignedIn={(u) => { setUser(u); go(home(u)); }} /></main>;

  const mine = SCREENS.filter((s) => s.roles.includes(user.role));
  const screen = mine.find((s) => s.path === path) ?? mine[0];
  return (
    <main className="wrap">
      <Header user={user} onSignOut={() => { signOut(); setUser(null); go("/"); }} />
      {user.role === "none" ? <p className="error">Your account has no role yet. Ask the control room to add you to a group.</p> : (
        <>
          <nav>{mine.map((s) => (
            <button key={s.path} className={s === screen ? "on" : ""} onClick={() => go(s.path)}>{s.label}</button>
          ))}</nav>
          {screen.render(user, go)}
        </>
      )}
    </main>
  );
}

const home = (u: User) => (u.role === "field" ? "/search" : SCREENS.find((s) => s.roles.includes(u.role))?.path ?? "/");

function Header({ user, onSignOut }: { user?: User; onSignOut?: () => void }) {
  return (
    <header>
      <strong>Phir Milenge</strong>{config.mock && <span className="mock">MOCK</span>}
      {user && <span className="who">{user.email} · {user.role} · {user.deskId} <button className="link" onClick={onSignOut}>Sign out</button></span>}
    </header>
  );
}

if ("serviceWorker" in navigator && !config.mock) navigator.serviceWorker.register("/sw.js");
createRoot(document.getElementById("root")!).render(<App />);
