import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, apiGet, apiPost, errorDetail } from "../api/client";
import type {
  Mac01ChartResponse,
  Mac01OrderListResponse,
  Mac01PerformanceResponse,
  Mac01SignalListResponse,
  Mac01StatusResponse,
} from "../api/types";
import { RUNNER_NOTICE, WHERE } from "../content";
import { KpiCard } from "../components/KpiCard";
import { StrategyChart } from "../components/StrategyChart";
import { isPaperDaemon, PaperRunnerStatus } from "../components/PaperRunnerStatus";

const BASE = "/api/v1/strategies/mac-01";
const REFRESH_MS = 30_000;

type Loaded = {
  status: Mac01StatusResponse;
  signals: Mac01SignalListResponse;
  orders: Mac01OrderListResponse;
  performance: Mac01PerformanceResponse;
  chart: Mac01ChartResponse;
};

type PageState = { status: "loading" } | { status: "unavailable"; detail: string } | { status: "ready"; data: Loaded };

function yesNo(value: boolean | null): string {
  if (value === null) {
    return "unknown";
  }
  return value ? "yes" : "no";
}

function money(value: string | null, available: boolean): string {
  return available && value !== null ? `$${value}` : "Unavailable";
}

function modeLabel(mode: "paper" | "live" | null): string {
  if (mode === "live") {
    return "LIVE · real money";
  }
  if (mode === "paper") {
    return "Paper · paper money";
  }
  return "Unknown · config invalid";
}

function sizeText(order: Mac01OrderListResponse["orders"][number]): string {
  if (order.side === "buy" && order.notional !== null) {
    return `$${order.notional} notional`;
  }
  return order.qty !== null ? `${order.qty} shares (full position)` : "unknown";
}

export function StrategyPage() {
  const [state, setState] = useState<PageState>({ status: "loading" });
  const [confirmKill, setConfirmKill] = useState(false);
  const [pending, setPending] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const mounted = useRef(false);
  const generation = useRef(0);
  const controller = useRef<AbortController | null>(null);

  useEffect(() => {
    document.title = "Strategy · Veytrix";
  }, []);

  const load = useCallback(async () => {
    if (!mounted.current) return;
    controller.current?.abort();
    const active = new AbortController();
    controller.current = active;
    const ticket = ++generation.current;
    let deadline = 0;
    try {
      const timeout = new Promise<never>((_resolve, reject) => {
        deadline = window.setTimeout(() => { active.abort(); reject(new Error("status timeout")); }, 10_000);
      });
      const [status, signals, orders, performance, chart] = await Promise.race([Promise.all([
        apiGet<Mac01StatusResponse>(`${BASE}/status`, { signal: active.signal }),
        apiGet<Mac01SignalListResponse>(`${BASE}/signals`, { signal: active.signal }),
        apiGet<Mac01OrderListResponse>(`${BASE}/orders`, { signal: active.signal }),
        apiGet<Mac01PerformanceResponse>(`${BASE}/performance`, { signal: active.signal }),
        apiGet<Mac01ChartResponse>(`${BASE}/chart`, { signal: active.signal }),
      ]), timeout]);
      if (!mounted.current || ticket !== generation.current || active.signal.aborted) return;
      if (!status || status.order_route !== "none" || (status.daemon !== undefined && !isPaperDaemon(status.daemon))) {
        throw new Error("invalid runner status");
      }
      setState({ status: "ready", data: { status, signals, orders, performance, chart } });
    } catch (error) {
      if (!mounted.current || ticket !== generation.current) return;
      const detail = error instanceof ApiError ? errorDetail(error.body) : null;
      setState({ status: "unavailable", detail: detail ?? "The MAC-01 API is not reachable." });
    } finally {
      window.clearTimeout(deadline);
    }
  }, []);

  useEffect(() => {
    mounted.current = true;
    void load();
    const refreshVisible = () => { if (document.visibilityState !== "hidden") void load(); };
    const timer = window.setInterval(refreshVisible, REFRESH_MS);
    window.addEventListener("focus", refreshVisible);
    document.addEventListener("visibilitychange", refreshVisible);
    return () => {
      mounted.current = false;
      generation.current += 1;
      controller.current?.abort();
      window.clearInterval(timer);
      window.removeEventListener("focus", refreshVisible);
      document.removeEventListener("visibilitychange", refreshVisible);
    };
  }, [load]);

  async function control(action: "pause" | "resume" | "kill-switch") {
    setPending(true);
    setActionError(null);
    try {
      await apiPost<Mac01StatusResponse>(`${BASE}/${action}`, {});
      setConfirmKill(false);
      await load();
    } catch (error) {
      const detail = error instanceof ApiError ? errorDetail(error.body) : null;
      setActionError(detail ?? "The control result could not be confirmed. Check the refreshed status before trying again.");
      await load();
    } finally {
      setPending(false);
    }
  }

  return (
    <div className="vx-page">
      <header className="space-y-2">
        <h1 className="vx-title">Strategy · MAC-01</h1>
        <p className="vx-lede">AAPL daily SMA 20/50 crossover. Long only, at most $100.</p>
      </header>

      {state.status === "loading" ? <p className="text-sm text-muted">Loading MAC-01 status.</p> : null}
      {state.status === "unavailable" ? (
        <p role="alert" className="vx-alert">
          {state.detail}
        </p>
      ) : null}

      {state.status === "ready" ? (
        <StrategyBody
          data={state.data}
          confirmKill={confirmKill}
          pending={pending}
          actionError={actionError}
          onPause={() => void control("pause")}
          onResume={() => void control("resume")}
          onKillRequest={() => setConfirmKill(true)}
          onKillCancel={() => setConfirmKill(false)}
          onKillConfirm={() => void control("kill-switch")}
        />
      ) : null}
    </div>
  );
}

type BodyProps = {
  data: Loaded;
  confirmKill: boolean;
  pending: boolean;
  actionError: string | null;
  onPause: () => void;
  onResume: () => void;
  onKillRequest: () => void;
  onKillCancel: () => void;
  onKillConfirm: () => void;
};

function StrategyBody({
  data,
  confirmKill,
  pending,
  actionError,
  onPause,
  onResume,
  onKillRequest,
  onKillCancel,
  onKillConfirm,
}: BodyProps) {
  const { status, signals, orders, performance, chart } = data;

  return (
    <>
      <p
        role="status"
        className="vx-card text-sm text-muted"
      >
        Mode: {modeLabel(status.config_mode)}. {RUNNER_NOTICE} There is no buy or sell button.
      </p>

      <section aria-labelledby="health" className="space-y-3">
        <h2 id="health" className="vx-section-title">
          Health
        </h2>
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <KpiCard
            label="Last run"
            value={status.last_run_status ?? "never"}
            detail={status.last_run_at ?? "No runner pass yet."}
            note={status.last_run_message ?? undefined}
          />
          <KpiCard
            label="Signal session"
            value={status.last_session_date ?? "none"}
            detail={`Strategy ${status.strategy_version ?? "unknown"}. Last mode ${status.last_mode ?? "none"}.`}
          />
          <KpiCard
            label="Controls"
            value={status.kill_switch ? "Kill switch on" : status.paused ? "Paused" : "Not paused"}
            detail={`Paused ${yesNo(status.paused)}. Config kill switch ${yesNo(status.config_kill_switch)}.`}
          />
          <KpiCard
            label="Caps"
            value={status.max_notional_per_trade !== null ? `$${status.max_notional_per_trade}` : "unknown"}
            detail={`Position cap $${status.max_position_notional ?? "?"}. ${status.max_orders_per_day ?? "?"} orders a day.`}
          />
        </div>
        <ul className="grid gap-1 text-sm text-muted sm:grid-cols-2">
          <li>Config valid: {yesNo(status.config_valid)}</li>
          <li>Submit orders in config: {yesNo(status.config_submit_orders)}</li>
          <li>Live enabled in config: {yesNo(status.config_live_enabled)}</li>
          <li>Expected account number set: {yesNo(status.config_expected_account_set)}</li>
        </ul>
      </section>

      <PaperRunnerStatus daemon={status.daemon} />

      <section aria-labelledby="controls" className="space-y-3">
        <h2 id="controls" className="vx-section-title">
          Controls
        </h2>
        <div className="flex flex-wrap gap-3">
          <button
            type="button"
            className="vx-btn"
            disabled={pending || status.paused}
            aria-describedby="mac01-pause-help"
            onClick={onPause}
          >
            Pause
          </button>
          <button
            type="button"
            className="vx-btn"
            disabled={pending || !status.paused}
            aria-describedby="mac01-pause-help"
            onClick={onResume}
          >
            Resume
          </button>
          {!confirmKill ? (
            <button
              type="button"
              className="vx-btn"
              disabled={pending || status.kill_switch}
              onClick={onKillRequest}
            >
              Engage kill switch
            </button>
          ) : (
            <>
              <button
                type="button"
                className="vx-btn"
                disabled={pending}
                onClick={onKillConfirm}
              >
                Confirm: block every MAC-01 order
              </button>
              <button
                type="button"
                className="vx-btn"
                disabled={pending}
                onClick={onKillCancel}
              >
                Cancel
              </button>
            </>
          )}
        </div>
        <p id="mac01-pause-help" className="text-sm text-muted">
          Strategy pause blocks MAC-01 buys and sells. Shared paper pause can also block this runner.
          Protective exits continue only in the separate internal simulated account.
        </p>
        <p className="text-sm text-muted">
          Releasing the kill switch needs the command line {WHERE}. These controls do not cancel an
          order that is already at Alpaca.
        </p>
        {actionError !== null ? (
          <p role="alert" className="vx-alert">
            {actionError}
          </p>
        ) : null}
      </section>

      <section aria-labelledby="chart" className="space-y-3">
        <h2 id="chart" className="vx-section-title">
          Chart
        </h2>
        {chart.available ? (
          <StrategyChart
            chart={chart}
            caption={`Adjusted daily closes from ${chart.source ?? "unknown"}, as of ${chart.as_of ?? "unknown"}.`}
          />
        ) : (
          <p className="text-sm text-muted">{chart.note}</p>
        )}
      </section>

      <section aria-labelledby="performance" className="space-y-3">
        <h2 id="performance" className="vx-section-title">
          Performance ({performance.mode})
        </h2>
        <div className="grid gap-4 sm:grid-cols-2">
          <KpiCard
            label="Realised P&L"
            value={money(performance.realised_pl, performance.realised_available)}
            detail={`${performance.filled_orders} filled order(s). Before fees.`}
          />
          <KpiCard
            label="Unrealised P&L"
            value={money(performance.unrealised_pl, performance.unrealised_available)}
            detail={
              performance.position_qty !== null
                ? `${performance.position_qty} shares as of ${performance.position_as_of ?? "unknown"}.`
                : "No position snapshot in this mode."
            }
          />
        </div>
        <p className="text-sm text-muted">{performance.note}</p>
      </section>

      <section aria-labelledby="signals" className="space-y-3">
        <h2 id="signals" className="vx-section-title">
          Signals
        </h2>
        {signals.signals.length === 0 ? (
          <p className="text-sm text-muted">No signals recorded yet.</p>
        ) : (
          <div className="overflow-x-auto rounded-md border border-line">
            <table className="w-full text-left text-sm">
              <caption className="sr-only">MAC-01 signals, newest first</caption>
              <thead className="bg-panel-2">
                <tr>
                  <th scope="col" className="px-3 py-2 font-medium">Session</th>
                  <th scope="col" className="px-3 py-2 font-medium">Signal</th>
                  <th scope="col" className="px-3 py-2 font-medium">Close</th>
                  <th scope="col" className="px-3 py-2 font-medium">SMA fast / slow</th>
                  <th scope="col" className="px-3 py-2 font-medium">Decision</th>
                </tr>
              </thead>
              <tbody>
                {signals.signals.map((signal) => (
                  <tr key={`${signal.strategy_version}-${signal.session_date}`} className="border-t border-line">
                    <td className="px-3 py-2 font-mono">{signal.session_date}</td>
                    <td className="px-3 py-2">{signal.side}</td>
                    <td className="px-3 py-2 font-mono">{signal.close}</td>
                    <td className="px-3 py-2 font-mono">
                      {signal.fast_cur} / {signal.slow_cur}
                    </td>
                    <td className="px-3 py-2">
                      {signal.decision}: {signal.decision_reason}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section aria-labelledby="orders" className="space-y-3">
        <h2 id="orders" className="vx-section-title">
          Orders
        </h2>
        {orders.orders.length === 0 ? (
          <p className="text-sm text-muted">No orders recorded.</p>
        ) : (
          <div className="overflow-x-auto rounded-md border border-line">
            <table className="w-full text-left text-sm">
              <caption className="sr-only">MAC-01 orders, newest first</caption>
              <thead className="bg-panel-2">
                <tr>
                  <th scope="col" className="px-3 py-2 font-medium">Session</th>
                  <th scope="col" className="px-3 py-2 font-medium">Mode</th>
                  <th scope="col" className="px-3 py-2 font-medium">Side</th>
                  <th scope="col" className="px-3 py-2 font-medium">Size</th>
                  <th scope="col" className="px-3 py-2 font-medium">Status</th>
                  <th scope="col" className="px-3 py-2 font-medium">Filled</th>
                </tr>
              </thead>
              <tbody>
                {orders.orders.map((order) => (
                  <tr key={order.client_order_id} className="border-t border-line">
                    <td className="px-3 py-2 font-mono">{order.session_date}</td>
                    <td className="px-3 py-2">{order.mode}</td>
                    <td className="px-3 py-2">{order.side}</td>
                    <td className="px-3 py-2 font-mono">{sizeText(order)}</td>
                    <td className="px-3 py-2">{order.status}</td>
                    <td className="px-3 py-2 font-mono">
                      {order.filled_qty}
                      {order.filled_avg_price !== null ? ` at $${order.filled_avg_price}` : ""}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  );
}
