import { useEffect, useState } from "react";
import { apiGet } from "../api/client";
import type { Mac01ScheduleResponse } from "../api/types";
import { isPaperDaemon, PaperRunnerStatus } from "../components/PaperRunnerStatus";

const UNAVAILABLE = "Scheduler status is unavailable. No run was started.";

type LoadState =
  | { status: "loading" }
  | { status: "unavailable" }
  | { status: "ready"; payload: Mac01ScheduleResponse };

function isSchedule(value: Mac01ScheduleResponse): boolean {
  if (!value || typeof value !== "object") return false;
  return (
    value.strategy === "mac-01" &&
    value.timezone === "America/New_York" &&
    value.run_clock === "09:35" &&
    value.delay_after_open_minutes === 5 &&
    (value.calendar === "not_read" || value.calendar === "daemon_observed") &&
    typeof value.next_session === "string" &&
    typeof value.running === "boolean" &&
    ["running", "absent", "stale", "unavailable"].includes(value.process) &&
    typeof value.submit_flag === "boolean" &&
    value.can_start === false &&
    value.alpaca_called === false &&
    value.execution_permitted === false &&
    value.order_submitted === false &&
    value.order_route === "absent" &&
    ["local_config", "hosted_paper_config", "daemon_status"].includes(value.source) &&
    typeof value.note === "string" && value.note.length > 0 &&
    (value.daemon === undefined || isPaperDaemon(value.daemon))
  );
}

function flag(value: boolean | null): string {
  if (value === null) {
    return "unknown";
  }
  return value ? "true" : "false";
}

export function SchedulePage() {
  const [state, setState] = useState<LoadState>({ status: "loading" });

  useEffect(() => {
    document.title = "Scheduler · Veytrix";
  }, []);

  useEffect(() => {
    let cancelled = false;
    let generation = 0;
    let controller: AbortController | undefined;
    let deadline: number | undefined;
    const load = () => {
      controller?.abort();
      window.clearTimeout(deadline);
      const active = new AbortController();
      controller = active;
      const ticket = ++generation;
      const current = () => !cancelled && ticket === generation && !active.signal.aborted;
      deadline = window.setTimeout(() => {
        if (current()) setState({ status: "unavailable" });
        active.abort();
      }, 10_000);
      void apiGet<Mac01ScheduleResponse>("/api/v1/strategies/mac-01/schedule", { signal: active.signal })
        .then((payload) => {
          if (current()) setState(isSchedule(payload) ? { status: "ready", payload } : { status: "unavailable" });
        })
        .catch(() => { if (current()) setState({ status: "unavailable" }); })
        .finally(() => { if (ticket === generation) window.clearTimeout(deadline); });
    };
    const refreshVisible = () => { if (document.visibilityState !== "hidden") load(); };
    load();
    const poll = window.setInterval(refreshVisible, 30_000);
    window.addEventListener("focus", refreshVisible);
    document.addEventListener("visibilitychange", refreshVisible);
    return () => {
      cancelled = true;
      controller?.abort();
      window.clearTimeout(deadline);
      window.clearInterval(poll);
      window.removeEventListener("focus", refreshVisible);
      document.removeEventListener("visibilitychange", refreshVisible);
    };
  }, []);

  const schedule = state.status === "ready" ? state.payload : null;

  return (
    <div className="vx-page">
      <div>
        <h1 className="vx-title">Scheduler</h1>
        <p className="vx-lede">
          MAC-01 evaluates AAPL five minutes after the official session open. The published
          regular-session clock is 09:35 America/New_York. The daemon reports its observed schedule here.
        </p>
      </div>
      {state.status === "loading" ? <p className="text-sm text-muted">Loading scheduler status.</p> : null}
      {state.status === "unavailable" ? (
        <p className="vx-alert" role="alert">
          {UNAVAILABLE}
        </p>
      ) : null}
      {schedule ? <PaperRunnerStatus daemon={schedule.daemon} /> : null}
      {schedule ? (
        <dl className="grid max-w-xl gap-3 vx-card text-sm">
          <div className="flex justify-between gap-4">
            <dt>Clock</dt>
            <dd className="font-mono">
              {schedule.run_clock} {schedule.timezone}
            </dd>
          </div>
          <div className="flex justify-between gap-4">
            <dt>Calendar</dt>
            <dd className="font-mono">{schedule.calendar}</dd>
          </div>
          <div className="flex justify-between gap-4">
            <dt>Observed next session</dt>
            <dd className="font-mono">{schedule.next_session}</dd>
          </div>
          <div className="flex justify-between gap-4">
            <dt>Page can start a run</dt>
            <dd className="font-mono">{String(schedule.can_start)}</dd>
          </div>
          <div className="flex justify-between gap-4">
            <dt>Config submit orders</dt>
            <dd className="font-mono">{flag(schedule.config_submit_orders)}</dd>
          </div>
          <div className="flex justify-between gap-4">
            <dt>Page called Alpaca</dt>
            <dd className="font-mono">{String(schedule.alpaca_called)}</dd>
          </div>
        </dl>
      ) : null}
      {schedule ? <p className="max-w-3xl text-sm text-muted">{schedule.note}</p> : null}
    </div>
  );
}
