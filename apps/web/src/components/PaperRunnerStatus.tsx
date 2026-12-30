import { useEffect, useId, useState } from "react";
import type { Mac01Daemon } from "../api/types";
import { dateLabel, readable } from "../paper/operations";

function timestamp(value: unknown): boolean {
  return value === null || (typeof value === "string" && Number.isFinite(Date.parse(value)));
}

export function isPaperDaemon(value: unknown): value is Mac01Daemon {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return false;
  const row = value as Record<string, unknown>;
  return ["running", "absent", "stale", "unavailable"].includes(String(row.process))
    && [null, "connected", "disconnected", "error", "not_configured"].includes(row.state as string | null)
    && ["fresh", "connected", "submission_enabled", "strategy_paused"].every((key) => typeof row[key] === "boolean")
    && ["dry_run", "owner_paused"].every((key) => row[key] === null || typeof row[key] === "boolean")
    && timestamp(row.checked_at) && timestamp(row.next_run_at)
    && (row.block_reason === null || typeof row.block_reason === "string");
}

export function paperRunnerView(daemon: Mac01Daemon | undefined, now: number) {
  if (!isPaperDaemon(daemon)) return {
    fresh: false, process: "Status unavailable", connection: "Unconfirmed", readiness: "Unconfirmed",
  };
  const age = daemon.checked_at === null ? Number.NaN : now - Date.parse(daemon.checked_at);
  const fresh = daemon.process === "running" && daemon.fresh && age >= 0 && age <= 120_000;
  const process = daemon.process === "absent" ? "Not observed"
    : daemon.process === "unavailable" ? "Status unavailable"
    : fresh ? "Running · fresh heartbeat" : "Heartbeat stale";
  const connection = !fresh ? "Unconfirmed" : daemon.connected && daemon.state === "connected" ? "Connected"
    : daemon.state === "not_configured" ? "Not configured" : daemon.state === "error" ? "Connection error" : "Disconnected";
  const readiness = !fresh ? "Unconfirmed"
    : daemon.owner_paused === true || daemon.strategy_paused ? "Paused"
    : daemon.dry_run === true ? "Dry run"
    : connection !== "Connected" || daemon.owner_paused !== false || daemon.dry_run !== false
      || !daemon.submission_enabled || daemon.block_reason !== null ? "Blocked"
    : "Ready for eligible signals";
  return { fresh, process, connection, readiness };
}

/** Observation only: readiness never claims an eligible signal or a submitted order. */
export function PaperRunnerStatus({ daemon }: { daemon?: Mac01Daemon }) {
  const id = useId();
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const clock = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(clock);
  }, []);
  const view = paperRunnerView(daemon, now);
  const valid = isPaperDaemon(daemon) ? daemon : undefined;
  const upcoming = view.fresh && valid?.next_run_at && Date.parse(valid.next_run_at) > now;
  return (
    <section aria-labelledby={id} className="space-y-3">
      <h2 id={id} className="vx-section-title">Paper runner readiness</h2>
      <dl className="vx-card grid min-w-0 gap-4 text-sm sm:grid-cols-2 lg:grid-cols-3">
        <div><dt className="text-muted">Process</dt><dd className="mt-1 break-words">{view.process}</dd></div>
        <div><dt className="text-muted">Alpaca paper connection</dt><dd className="mt-1 break-words">{view.connection}</dd></div>
        <div><dt className="text-muted">Submission readiness</dt><dd className="mt-1 break-words">{view.readiness}</dd></div>
        <div><dt className="text-muted">Last heartbeat</dt><dd className="mt-1 break-words">{dateLabel(valid?.checked_at)}</dd></div>
        <div><dt className="text-muted">{upcoming ? "Next scheduled run" : "Last observed schedule"}</dt><dd className="mt-1 break-words">{dateLabel(valid?.next_run_at)}</dd></div>
        {valid?.block_reason ? <div><dt className="text-muted">{view.fresh ? "Blocker" : "Last recorded blocker"}</dt><dd className="mt-1 break-words">{readable(valid.block_reason)}</dd></div> : null}
      </dl>
      <p className="text-sm text-muted">Readiness reflects the latest daemon checks. A run still needs an eligible signal, the permitted market window and risk checks. Startup or an unpause can trigger an earlier evaluation.</p>
    </section>
  );
}
