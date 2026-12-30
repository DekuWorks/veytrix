import { useId } from "react";
import { Link } from "react-router-dom";
import {
  dateLabel, DESK_NAMES, money, percentage, readable, snapshotCurrent, workerCurrent,
  type PaperAnalysis, type PaperDesk,
} from "./operations";
import type { PaperOperationsModel } from "./usePaperOperations";
import "./operations.css";

function Stamp({ value }: { value: string | null | undefined }) {
  return value ? <time dateTime={value}>{dateLabel(value)}</time> : <>Not recorded</>;
}

export function sourceName(source: string | null | undefined): string {
  const labels: Record<string, string> = {
    "alpaca-crypto-us": "Alpaca crypto · US feed", "alpaca-iex-daily": "Alpaca IEX · daily",
    "coinbase-exchange": "Coinbase Exchange", "internal-ledger": "Internal paper ledger",
    "paper-ledger": "Internal paper ledger", "sec-edgar": "SEC EDGAR", none: "No source connected",
  };
  return source ? labels[source] ?? source : "Source unavailable";
}

function availability(model: PaperOperationsModel): string {
  const { data, status, now } = model;
  if (!data) return status === "loading" ? "Checking worker" : "Worker status unavailable";
  if (!data.enabled) return "Simulation not enabled";
  if (!snapshotCurrent(data, status, now)) return "Snapshot out of date";
  return workerCurrent(data, status, now) ? "Worker connected" : "Worker heartbeat stale";
}

export function deskState(desk: PaperDesk | undefined, model: PaperOperationsModel): string {
  if (!desk) return "No job reported";
  if (!workerCurrent(model.data, model.status, model.now)) return "Status unconfirmed";
  return readable(desk.state);
}

export function PaperOperationsHeader({
  model, title = "Paper operations", controls = false, compact = false,
}: { model: PaperOperationsModel; title?: string; controls?: boolean; compact?: boolean }) {
  const id = useId();
  const pauseHelpId = `${id}-pause-help`;
  const { data, status, refreshing, controlPending, controlNote, now } = model;
  const current = snapshotCurrent(data, status, now);
  const connected = workerCurrent(data, status, now);
  const account = data?.account;
  return (
    <section className={`po-panel po-header${compact ? " po-compact" : ""}`} aria-labelledby={id}>
      <div className="po-heading">
        <div>
          <p className="po-eyebrow">Internal simulation · virtual funds</p>
          <h2 id={id}>{title}</h2>
        </div>
        <div className="po-actions">
          <button type="button" className="vx-btn" onClick={() => { if (!refreshing && !controlPending) model.refresh(); }}
            aria-disabled={refreshing || controlPending}>
            {refreshing ? "Refreshing…" : "Refresh operations"}
          </button>
          {controls && data?.enabled && account ? (
            <button type="button" className="vx-btn" onClick={() => { if (current && !refreshing && !controlPending) void model.setPaused(!account.paused); }}
              aria-describedby={pauseHelpId}
              aria-disabled={refreshing || controlPending}
              disabled={!current}>
              {controlPending ? "Updating account…" : account.paused ? "Resume simulation" : "Pause simulation"}
            </button>
          ) : null}
        </div>
      </div>
      <div className="po-labels">
        <span className={`po-badge${connected && data?.enabled ? " po-good" : " po-warn"}`}>{availability(model)}</span>
        {account ? <span className="po-badge">{account.paused ? "Account paused" : account.risk?.halted ? "New entries on hold" : "Account open"}</span> : null}
      </div>
      {status === "loading" && !data ? <p className="po-note">Loading stored jobs and simulated results.</p> : null}
      {status === "error" && !data ? <p className="po-notice" role="status">Paper operations are unavailable. Refresh to check again.</p> : null}
      {data && !current ? <p className="po-notice" role="status">This is the last recorded snapshot. Current worker and account status could not be confirmed.</p> : null}
      {data && !data.enabled ? <p className="po-note">Scheduled internal simulation is not enabled. Stored records remain available.</p> : null}
      {data && data.enabled && current && !connected ? <p className="po-notice">The worker has no fresh heartbeat. These records do not confirm that jobs are running now.</p> : null}
      {account?.risk?.halted && !account.paused ? <p className="po-notice" role="status">New simulated entries are on hold: {readable(account.risk.reason)}. Protective exit checks continue.</p> : null}
      {data ? (
        <>
          {!compact ? <dl className="po-counts">
            <div><dt>Jobs running</dt><dd>{connected ? data.desks.filter((desk) => desk.state === "running").length : "Unconfirmed"}</dd></div>
            <div><dt>Blocked desks</dt><dd>{data.desks.filter((desk) => desk.state === "blocked" || desk.state === "failed").length}</dd></div>
            <div><dt>Scheduled desks</dt><dd>{data.desks.filter((desk) => desk.interval_seconds > 0).length}</dd></div>
            <div><dt>Open simulations</dt><dd>{data.positions.length}</dd></div>
            <div><dt>Recorded analyses</dt><dd>{data.analyses.length}</dd></div>
            <div><dt>Recent work events</dt><dd>{data.events.length}</dd></div>
          </dl> : null}
          <p className="po-note">Snapshot <Stamp value={data.generated_at} />. Worker heartbeat <Stamp value={data.worker.heartbeat_at} />.</p>
          {!compact ? <p className="po-note">Running counts jobs executing now. Idle desks follow their scheduled next run.</p> : null}
        </>
      ) : null}
      {controlNote ? <p className="po-notice" role="status">{controlNote}</p> : null}
      {controls && data?.enabled && account ? <p id={pauseHelpId} className="po-note">Pause blocks new simulated entries; the worker continues monitoring existing positions for protective exits.</p> : null}
    </section>
  );
}

function Metric({ label, value }: { label: string; value: string }) {
  return <div><dt>{label}</dt><dd>{value}</dd></div>;
}

export function PaperAccountPanel({ model }: { model: PaperOperationsModel }) {
  const { data } = model;
  const account = data?.account;
  const current = snapshotCurrent(data, model.status, model.now);
  const reconciled = account?.reconciliation_ok !== false;
  const pnlAvailable = account?.pnl_available === true && reconciled;
  const valued = pnlAvailable && account?.marks_fresh && current;
  return (
    <section className="po-stack" aria-label="Internal simulated account">
      <PaperOperationsHeader model={model} title="Simulated account" controls />
      <p className="po-note">This is Veytrix’s internal virtual account. Its cash, positions and fills are separate from any connected brokerage account.</p>
      {data && !account ? <p className="po-notice">The virtual account has not been initialized yet.</p> : null}
      {account ? (
        <div className="po-panel">
          <dl className="po-money-grid">
            <Metric label="Account equity" value={money(valued ? account.equity : null)} />
            <Metric label="Virtual cash" value={money(reconciled ? account.cash : null)} />
            <Metric label="Open market value" value={money(valued ? account.market_value : null)} />
            <Metric label="Unrealized P&L" value={money(valued ? account.unrealized_pnl : null)} />
            <Metric label="Realized P&L" value={money(pnlAvailable ? account.realized_pnl : null)} />
            <Metric label="Simulated fees" value={money(reconciled ? account.fees : null)} />
          </dl>
          {!reconciled ? <p className="po-notice">Ledger reconciliation failed. Account totals and P&L are unavailable until balances match the recorded fills.</p>
            : !account.pnl_available ? <p className="po-notice">P&L is unavailable. {account.pnl_unavailable_reason ? readable(account.pnl_unavailable_reason) : "A permitted valuation source and complete ledger are required."}</p>
            : !account.marks_fresh ? <p className="po-notice">Current marks are unavailable or stale. Equity and unrealized P&L are unavailable until fresh marks return.</p> : null}
          <p className="po-note">Starting virtual balance {money(account.starting_cash)}. Account updated <Stamp value={account.updated_at} />.</p>
          <details className="po-policy">
            <summary>Simulation policy</summary>
            {account.fill_method ? <p className="po-note">Fill method: {readable(account.fill_method)}.</p> : null}
            <dl className="po-detail-grid">
              <Metric label="Risk per position" value={percentage(account.policy.risk_fraction)} />
              <Metric label="Maximum position allocation" value={percentage(account.policy.max_position_fraction)} />
              <Metric label="Maximum gross allocation" value={percentage(account.policy.max_gross_fraction)} />
              <Metric label="Daily loss limit" value={percentage(account.policy.daily_loss_fraction)} />
              <Metric label="Weekly loss limit" value={percentage(account.policy.weekly_loss_fraction)} />
              <Metric label="Fee assumption" value={account.policy.fee_bps === null ? "Unavailable" : `${account.policy.fee_bps} basis points`} />
              <Metric label="Slippage assumption" value={account.policy.slippage_bps === null ? "Unavailable" : `${account.policy.slippage_bps} basis points`} />
            </dl>
          </details>
        </div>
      ) : null}
      {data ? (
        <>
          <section className="po-stack" aria-labelledby="paper-open-positions">
            <div className="po-heading"><h2 id="paper-open-positions">Simulated positions</h2><span className="po-note">{data.positions.length} open</span></div>
            {data.positions.length === 0 ? <p className="po-empty">No simulated positions are open.</p> : (
              <ul className="po-card-grid">
                {data.positions.map((position) => (
                  <li key={position.id} className="po-panel">
                    <div className="po-heading"><h3>{position.symbol}</h3><span className="po-badge">Simulated</span></div>
                    <p className="po-note">{DESK_NAMES[position.agent_code] ?? position.agent_code} · {position.quantity} units</p>
                    <dl className="po-detail-grid">
                      <Metric label="Entry" value={money(position.entry_price)} />
                      <Metric label="Latest mark" value={money(account?.marks_fresh && current ? position.mark_price : null)} />
                      <Metric label="Stop" value={money(position.stop_price)} />
                      <Metric label="Target" value={money(position.target_price)} />
                      <Metric label="Unrealized P&L" value={money(valued ? position.unrealized_pnl : null)} />
                      <Metric label="Entry fee" value={money(position.entry_fee)} />
                    </dl>
                    <p className="po-note">{sourceName(position.source_id)} · Mark <Stamp value={position.mark_at} /></p>
                    <p className="po-note">Opened <Stamp value={position.opened_at} /></p>
                  </li>
                ))}
              </ul>
            )}
          </section>
          <section className="po-stack" aria-labelledby="paper-fill-history">
            <h2 id="paper-fill-history">Simulated fill history</h2>
            {account?.fills_count !== undefined && account.fills_count > data.fills.length ? <p className="po-note">Showing {data.fills.length} most recent fills of {account.fills_count} recorded.</p> : null}
            {data.fills.length === 0 ? <p className="po-empty">No simulated fills have been recorded.</p> : (
              <div className="vx-table-scroll po-fill-table" role="region" aria-label="Scrollable simulated fills" tabIndex={0}>
                <table>
                  <caption>Stored internal fills, including fee assumptions. All amounts are USD.</caption>
                  <thead><tr><th scope="col">Instrument / desk</th><th scope="col">Action</th><th scope="col">Quantity</th><th scope="col">Price</th><th scope="col">Fee</th><th scope="col">Realized P&L</th><th scope="col">Source / recorded</th></tr></thead>
                  <tbody>{data.fills.map((fill) => (
                    <tr key={fill.id}>
                      <th scope="row">{fill.symbol}<span>{DESK_NAMES[fill.agent_code] ?? fill.agent_code}</span></th>
                      <td>{readable(fill.side)}<span>{readable(fill.reason)}</span></td>
                      <td>{fill.quantity}</td><td>{money(fill.price)}</td><td>{money(fill.fee)}</td>
                      <td>{money(pnlAvailable ? fill.realized_pnl : null)}</td>
                      <td>{sourceName(fill.source_id)}<span><Stamp value={fill.created_at} /></span><span>Bar <Stamp value={fill.bar_at} /></span></td>
                    </tr>
                  ))}</tbody>
                </table>
              </div>
            )}
          </section>
        </>
      ) : null}
    </section>
  );
}

export function PaperDeskCards({ model, agentCode, links = true }: {
  model: PaperOperationsModel; agentCode?: string; links?: boolean;
}) {
  const desks = model.data?.desks.filter((desk) => !agentCode || desk.agent_code === agentCode) ?? [];
  const connected = workerCurrent(model.data, model.status, model.now);
  if (!model.data) return <p className="po-note">{model.status === "loading" ? "Loading desk jobs." : "Desk jobs are unavailable."}</p>;
  if (desks.length === 0) return <p className="po-empty">No operational job has been reported{agentCode ? " for this desk" : " yet"}.</p>;
  return (
    <ul className="po-card-grid" aria-label="Operational desk jobs">
      {desks.map((desk) => (
        <li key={desk.agent_code} className="po-panel">
          <div className="po-heading">
            <h3>{DESK_NAMES[desk.agent_code] ?? desk.agent_code}</h3>
            <span className={`po-badge${connected && desk.state === "running" ? " po-good" : desk.state === "blocked" || desk.state === "failed" || !connected ? " po-warn" : ""}`}>{deskState(desk, model)}</span>
          </div>
          <p className="po-job">{readable(desk.job_kind)}</p>
          <p>{desk.latest_summary ?? "No completed result has been recorded for this job."}</p>
          {desk.block_reason ? <p className="po-notice">Blocked: {readable(desk.block_reason)}</p> : null}
          <dl className="po-desk-meta">
            <div><dt>Last success</dt><dd><Stamp value={desk.last_success_at} /></dd></div>
            <div><dt>Next run</dt><dd><Stamp value={desk.next_run_at} /></dd></div>
            <div><dt>Source</dt><dd>{sourceName(desk.source_id)}</dd></div>
            <div><dt>Data as of</dt><dd><Stamp value={desk.data_at} /></dd></div>
          </dl>
          {links ? <Link className="po-link" to={`/agency/${desk.agent_code}`}>View {DESK_NAMES[desk.agent_code] ?? desk.agent_code} desk</Link> : null}
        </li>
      ))}
    </ul>
  );
}

export function PaperWorkEvents({ model, limit = 30, compact = false }: {
  model: PaperOperationsModel; limit?: number; compact?: boolean;
}) {
  if (!model.data) return <p className="po-note">{model.status === "loading" ? "Loading work events." : "Work events are unavailable."}</p>;
  const events = [...model.data.events].sort((a, b) => Date.parse(b.occurred_at) - Date.parse(a.occurred_at)).slice(0, limit);
  if (events.length === 0) return <p className="po-empty">No work events have been recorded yet.</p>;
  return (
    <ol className={`po-events${compact ? " po-compact" : ""}`} aria-label="Recorded paper work">
      {events.map((event) => (
        <li key={event.id}>
          <div className="po-event-top"><strong>{DESK_NAMES[event.agent_code] ?? event.agent_code}</strong><span className={`po-badge${/blocked|fail|reject|stale/i.test(event.event_type) ? " po-warn" : ""}`}>{readable(event.event_type)}</span></div>
          <p>{event.summary}</p>
          <p className="po-note"><Stamp value={event.occurred_at} /></p>
        </li>
      ))}
    </ol>
  );
}

function analysisFacts(analysis: PaperAnalysis): { label: string; value: string }[] {
  const labels: Record<string, string> = {
    entry: "Entry scenario", stop: "Invalidation / stop", target: "Target scenario",
    support: "Support", resistance: "Resistance", trend: "Trend", risk_reward: "Reward / risk",
  };
  return Object.entries(labels).flatMap(([key, label]) => {
    const value = analysis.details[key];
    if (value === undefined || value === null || (typeof value !== "string" && typeof value !== "number")) return [];
    const raw = String(value);
    const isNumber = /^-?\d+(?:\.\d+)?$/.test(raw) && Number.isFinite(Number(raw));
    return [{ label, value: key === "trend" ? readable(raw) : key === "risk_reward" ? isNumber ? `${raw}×` : raw : money(raw) }];
  });
}

export function PaperAnalysisCards({ model, symbol, agentCode }: {
  model: PaperOperationsModel; symbol?: string; agentCode?: string;
}) {
  const id = useId();
  const rows = model.data?.analyses.filter((row) => (!symbol || row.symbol?.replaceAll("/", "-") === symbol.replaceAll("/", "-")) && (!agentCode || row.agent_code === agentCode)) ?? [];
  return (
    <section className="po-stack" aria-labelledby={id}>
      <h2 id={id}>Recorded desk analysis</h2>
      <p className="po-note">Stored analysis uses the source and timeframe shown on each result. Entry, stop and target levels are simulation scenarios.</p>
      {!model.data ? <p className="po-note">{model.status === "loading" ? "Loading recorded analyses." : "Recorded analyses are unavailable."}</p>
        : rows.length === 0 ? <p className="po-empty">No recorded analysis is available{symbol ? ` for ${symbol}` : ""}.</p> : (
          <ul className="po-card-grid">
            {rows.map((row, index) => (
              <li key={`${row.agent_code}-${row.symbol}-${row.created_at}-${index}`} className="po-panel">
                <div className="po-heading"><h3>{row.symbol ?? DESK_NAMES[row.agent_code] ?? row.agent_code}{row.timeframe ? ` · ${row.timeframe}` : ""}</h3><span className={`po-badge${row.status === "unavailable" || row.status === "rejected" ? " po-warn" : ""}`}>{readable(row.status)}</span></div>
                <p className="po-note">{DESK_NAMES[row.agent_code] ?? row.agent_code} · {sourceName(row.source_id)}</p>
                {row.details.experimental === true ? <p className="po-note">Experimental strategy</p> : null}
                <p>{row.summary}</p>
                {analysisFacts(row).length ? <dl className="po-detail-grid">{analysisFacts(row).map((fact) => <Metric key={fact.label} label={fact.label} value={fact.value} />)}</dl> : null}
                <p className="po-note">Data as of <Stamp value={row.data_at} />. Analysis recorded <Stamp value={row.created_at} />.</p>
              </li>
            ))}
          </ul>
        )}
    </section>
  );
}
