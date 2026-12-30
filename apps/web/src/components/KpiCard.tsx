type KpiCardProps = {
  label: string;
  value: string;
  detail: string;
  activity?: string;
  note?: string;
  extra?: string;
  position?: string;
  tone?: "accent" | "warning" | "muted";
};

export function KpiCard({ label, value, detail, activity, note, extra, position, tone = "accent" }: KpiCardProps) {
  const valueColor = tone === "warning" ? "text-warn" : tone === "muted" ? "text-muted" : "text-jade-2";
  return (
    <article className="vx-card">
      <h3 className="text-sm text-muted">{label}</h3>
      <p className={`mt-3 break-words font-mono text-[clamp(1.35rem,3vw,1.75rem)] leading-tight tracking-tight ${valueColor}`}>{value}</p>
      <p className="vx-copy">{detail}</p>
      {activity !== undefined ? <p className="vx-copy">{activity}</p> : null}
      {note !== undefined ? <p className="vx-copy">{note}</p> : null}
      {extra !== undefined ? <p className="vx-copy">{extra}</p> : null}
      {position !== undefined ? <p className="vx-copy">{position}</p> : null}
    </article>
  );
}
