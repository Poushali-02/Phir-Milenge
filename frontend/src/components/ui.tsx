import type { ReactNode } from "react";

export function Card({ title, children, tone }: { title?: ReactNode; children: ReactNode; tone?: "warn" | "ok" | "bad" }) {
  return (
    <section className={`card ${tone ?? ""}`}>
      {title && <h2>{title}</h2>}
      {children}
    </section>
  );
}

export function ErrorBox({ error }: { error: string | null }) {
  return error ? <p className="error" role="alert">{error}</p> : null;
}

export function Badge({ children, tone }: { children: ReactNode; tone?: "warn" | "ok" | "bad" | "info" }) {
  return <span className={`badge ${tone ?? "info"}`}>{children}</span>;
}

export const errMsg = (e: unknown) => (e instanceof Error ? e.message : String(e));
