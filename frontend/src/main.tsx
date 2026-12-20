import { useEffect, useRef, useState } from "react";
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

type Screen = {
  path: string;
  label: string;
  shortLabel: string;
  icon: JSX.Element;
  roles: Role[];
  render: (u: User, go: (p: string) => void) => JSX.Element;
};

const iconProps = {
  width: 22,
  height: 22,
  viewBox: "0 0 24 24",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 2,
  strokeLinecap: "round" as const,
  strokeLinejoin: "round" as const,
  "aria-hidden": true as const,
};

const ICONS = {
  intake: (
    <svg {...iconProps}>
      <path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2" />
      <circle cx="9" cy="7" r="4" />
      <line x1="19" y1="8" x2="19" y2="14" />
      <line x1="22" y1="11" x2="16" y2="11" />
    </svg>
  ),
  verify: (
    <svg {...iconProps}>
      <path d="M9 11l3 3L22 4" />
      <path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11" />
    </svg>
  ),
  search: (
    <svg {...iconProps}>
      <circle cx="11" cy="11" r="8" />
      <line x1="21" y1="21" x2="16.65" y2="16.65" />
    </svg>
  ),
  status: (
    <svg {...iconProps}>
      <polyline points="22 12 18 12 15 21 9 3 6 12 2 12" />
    </svg>
  ),
  scan: (
    <svg {...iconProps}>
      <path d="M3 7V5a2 2 0 0 1 2-2h2" />
      <path d="M17 3h2a2 2 0 0 1 2 2v2" />
      <path d="M21 17v2a2 2 0 0 1-2 2h-2" />
      <path d="M7 21H5a2 2 0 0 1-2-2v-2" />
      <rect x="7" y="7" width="4" height="4" />
      <rect x="13" y="7" width="4" height="4" />
      <rect x="7" y="13" width="4" height="4" />
      <path d="M13 13h4v4h-4z" />
    </svg>
  ),
  found: (
    <svg {...iconProps}>
      <path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2" />
      <circle cx="12" cy="7" r="4" />
    </svg>
  ),
  ishaara: (
    <svg {...iconProps}>
      <path d="M12 1a3 3 0 0 0-3 3v8a3 3 0 0 0 6 0V4a3 3 0 0 0-3-3z" />
      <path d="M19 10v2a7 7 0 0 1-14 0v-2" />
      <line x1="12" y1="19" x2="12" y2="23" />
      <line x1="8" y1="23" x2="16" y2="23" />
    </svg>
  ),
  controlRoom: (
    <svg {...iconProps}>
      <rect x="3" y="3" width="7" height="7" rx="1" />
      <rect x="14" y="3" width="7" height="7" rx="1" />
      <rect x="14" y="14" width="7" height="7" rx="1" />
      <rect x="3" y="14" width="7" height="7" rx="1" />
    </svg>
  ),
  privacy: (
    <svg {...iconProps}>
      <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />
    </svg>
  ),
  map: (
    <svg {...iconProps}>
      <polygon points="1 6 1 22 8 18 16 22 23 18 23 2 16 6 8 2 1 6" />
      <line x1="8" y1="2" x2="8" y2="18" />
      <line x1="16" y1="6" x2="16" y2="22" />
    </svg>
  ),
};

const SCREENS: Screen[] = [
  { path: "/intake", label: "Family intake", shortLabel: "Intake", icon: ICONS.intake, roles: ["desk"], render: (u) => <ClusterIntake user={u} /> },
  { path: "/queue", label: "Verify", shortLabel: "Verify", icon: ICONS.verify, roles: ["desk"], render: (u) => <Queue user={u} /> },
  { path: "/search", label: "Active searches", shortLabel: "Searches", icon: ICONS.search, roles: ["field", "desk"], render: (_, go) => <Search go={go} /> },
  { path: "/control", label: "Search status", shortLabel: "Status", icon: ICONS.status, roles: ["desk", "admin"], render: (u) => <Control user={u} /> },
  { path: "/map", label: "Map", shortLabel: "Map", icon: ICONS.map, roles: ["field", "desk", "admin"], render: (u, go) => <MapScreen user={u} go={go} /> },
  { path: "/scan", label: "Scan band", shortLabel: "Scan", icon: ICONS.scan, roles: ["field", "desk"], render: (_, go) => <QrScanner go={go} /> },
  { path: "/found", label: "Found person", shortLabel: "Found", icon: ICONS.found, roles: ["field", "desk"], render: () => <FoundIntake /> },
  { path: "/ishaara", label: "Ishaara", shortLabel: "Ishaara", icon: ICONS.ishaara, roles: ["field", "desk"], render: () => <Ishaara /> },
  { path: "/control-room", label: "Control room", shortLabel: "Records", icon: ICONS.controlRoom, roles: ["admin"], render: () => <ControlRoom /> },
  { path: "/privacy", label: "Privacy", shortLabel: "Privacy", icon: ICONS.privacy, roles: ["desk", "admin"], render: () => <Privacy /> },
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
  if (!user) return (
    <div className="app-shell">
      <Header />
      <main className="wrap narrow"><Login onSignedIn={(u) => { setUser(u); go(home(u)); }} /></main>
    </div>
  );

  const mine = SCREENS.filter((s) => s.roles.includes(user.role));
  const screen = mine.find((s) => s.path === path) ?? mine[0];
  return (
    <div className="app-shell">
      <Header user={user} onSignOut={() => { signOut(); setUser(null); go("/"); }} />
      {user.role !== "none" && <NavBar items={mine} active={screen} onSelect={(s) => go(s.path)} />}
      <main className="wrap">
        {user.role === "none" ? (
          <p className="error">Your account has no role yet. Ask the control room to add you to a group.</p>
        ) : (
          screen.render(user, go)
        )}
      </main>
    </div>
  );
}

function NavBar({ items, active, onSelect }: { items: Screen[]; active: Screen; onSelect: (s: Screen) => void }) {
  const activeRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    activeRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest", inline: "center" });
  }, [active.path]);

  return (
    <nav className="app-nav" aria-label="Main navigation">
      <div className="nav-inner">
        {items.map((s) => {
          const isOn = s === active;
          return (
            <button
              key={s.path}
              ref={isOn ? activeRef : undefined}
              type="button"
              className={isOn ? "nav-item on" : "nav-item"}
              aria-current={isOn ? "page" : undefined}
              onClick={() => onSelect(s)}
            >
              <span className="nav-icon">{s.icon}</span>
              <span className="nav-label-short">{s.shortLabel}</span>
              <span className="nav-label-full">{s.label}</span>
            </button>
          );
        })}
      </div>
    </nav>
  );
}

const home = (u: User) => (u.role === "field" ? "/search" : SCREENS.find((s) => s.roles.includes(u.role))?.path ?? "/");

function Header({ user, onSignOut }: { user?: User; onSignOut?: () => void }) {
  return (
    <header className="app-header">
      <div className="header-inner">
        <div className="brand">
          <strong>Phir Milenge</strong>
          {config.mock && <span className="mock">MOCK</span>}
        </div>
        {user && (
          <div className="who">
            <span className="who-text">{user.email} · {user.role} · {user.deskId}</span>
            <span className="who-compact">{user.role} · {user.deskId}</span>
            <button type="button" className="signout-btn" onClick={onSignOut}>Sign out</button>
          </div>
        )}
      </div>
    </header>
  );
}

if ("serviceWorker" in navigator && !config.mock) navigator.serviceWorker.register("/sw.js");
createRoot(document.getElementById("root")!).render(<App />);
