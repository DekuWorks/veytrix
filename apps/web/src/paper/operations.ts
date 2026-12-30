/** Stored internal simulation results. These are never brokerage positions. */
export type PaperPolicy = {
  risk_fraction: string | null;
  max_position_fraction: string | null;
  max_gross_fraction: string | null;
  daily_loss_fraction: string | null;
  weekly_loss_fraction: string | null;
  fee_bps: string | null;
  slippage_bps: string | null;
};

export type PaperAccount = {
  starting_cash: string | null;
  cash: string | null;
  realized_pnl: string | null;
  fees: string | null;
  market_value: string | null;
  unrealized_pnl: string | null;
  equity: string | null;
  marks_fresh: boolean;
  pnl_available: boolean;
  pnl_unavailable_reason?: string | null;
  paused: boolean;
  updated_at: string | null;
  policy: PaperPolicy;
  reconciliation_ok?: boolean;
  fills_count?: number;
  fill_method?: string;
  risk?: {
    halted: boolean;
    reason: string | null;
    exposure: string | null;
    daily_drawdown: string | null;
    weekly_drawdown: string | null;
  };
};

export type SimulatedPosition = {
  id: string;
  agent_code: string;
  symbol: string;
  quantity: string;
  entry_price: string;
  stop_price: string | null;
  target_price: string | null;
  entry_fee: string | null;
  mark_price: string | null;
  mark_at: string | null;
  opened_at: string | null;
  source_id: string | null;
  unrealized_pnl: string | null;
};

export type SimulatedFill = {
  id: string;
  agent_code: string;
  symbol: string;
  side: "buy" | "sell";
  quantity: string;
  price: string;
  fee: string | null;
  realized_pnl: string | null;
  reason: string | null;
  source_id: string | null;
  bar_at: string | null;
  created_at: string | null;
};

export type PaperAnalysis = {
  agent_code: string;
  symbol: string | null;
  timeframe: string | null;
  source_id: string | null;
  data_at: string | null;
  created_at: string | null;
  status: "watching" | "eligible" | "rejected" | "unavailable";
  summary: string;
  details: Record<string, unknown>;
};

export type PaperDesk = {
  agent_code: string;
  job_kind: string | null;
  state: "idle" | "running" | "blocked" | "paused" | "failed";
  heartbeat_at: string | null;
  last_success_at: string | null;
  next_run_at: string | null;
  interval_seconds: number;
  source_id: string | null;
  data_at: string | null;
  block_reason: string | null;
  latest_result_id: string | null;
  latest_summary: string | null;
};

export type PaperEvent = {
  id: string;
  agent_code: string;
  event_type: string;
  occurred_at: string;
  summary: string;
  details: Record<string, unknown>;
};

export type PaperOperations = {
  mode: "internal_paper";
  enabled: boolean;
  live_execution: false;
  order_submitted: false;
  generated_at: string;
  worker: { heartbeat_at: string | null; fresh: boolean };
  account: PaperAccount | null;
  positions: SimulatedPosition[];
  fills: SimulatedFill[];
  analyses: PaperAnalysis[];
  desks: PaperDesk[];
  events: PaperEvent[];
};

export type PaperControlResult = {
  paused: boolean;
  mode: "internal_paper";
  live_execution: false;
};

const MONEY = /^-?\d+(?:\.\d+)?$/;
const record = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);
const text = (value: unknown): value is string => typeof value === "string";
const optionalText = (value: unknown) => value === null || text(value);
const stamp = (value: unknown) => text(value) && Number.isFinite(Date.parse(value));
const optionalStamp = (value: unknown) => value === null || stamp(value);
const decimal = (value: unknown) => text(value) && value.length <= 128 && MONEY.test(value) && Number.isFinite(Number(value));
const optionalMoney = (value: unknown) => value === null || decimal(value);
const everyField = (row: Record<string, unknown>, keys: string[], valid: (value: unknown) => boolean) =>
  keys.every((key) => valid(row[key]));

function isAccount(value: unknown): value is PaperAccount | null {
  if (value === null) return true;
  if (!record(value) || !record(value.policy)) return false;
  return everyField(value, ["starting_cash", "cash", "realized_pnl", "fees", "market_value", "unrealized_pnl", "equity"], optionalMoney)
    && typeof value.marks_fresh === "boolean" && typeof value.pnl_available === "boolean"
    && typeof value.paused === "boolean" && optionalStamp(value.updated_at)
    && everyField(value.policy, ["risk_fraction", "max_position_fraction", "max_gross_fraction", "daily_loss_fraction", "weekly_loss_fraction", "fee_bps", "slippage_bps"], optionalMoney)
    && (value.pnl_unavailable_reason === undefined || optionalText(value.pnl_unavailable_reason))
    && (value.reconciliation_ok === undefined || typeof value.reconciliation_ok === "boolean")
    && (value.fills_count === undefined || (Number.isSafeInteger(value.fills_count) && Number(value.fills_count) >= 0))
    && (value.fill_method === undefined || text(value.fill_method))
    && (value.risk === undefined || (record(value.risk) && typeof value.risk.halted === "boolean"
      && optionalText(value.risk.reason)
      && everyField(value.risk, ["exposure", "daily_drawdown", "weekly_drawdown"], optionalMoney)));
}

/** Reject unsafe mode changes and malformed financial values at the display boundary. */
export function isPaperOperations(value: unknown): value is PaperOperations {
  if (!record(value) || value.mode !== "internal_paper" || value.live_execution !== false || value.order_submitted !== false
    || typeof value.enabled !== "boolean" || !stamp(value.generated_at) || !record(value.worker)
    || typeof value.worker.fresh !== "boolean" || !optionalStamp(value.worker.heartbeat_at) || !isAccount(value.account)) return false;
  if (!Array.isArray(value.positions) || !Array.isArray(value.fills) || !Array.isArray(value.analyses)
    || !Array.isArray(value.desks) || !Array.isArray(value.events)) return false;
  return value.positions.every((row) => record(row)
    && everyField(row, ["id", "agent_code", "symbol"], text)
    && everyField(row, ["quantity", "entry_price"], decimal)
    && everyField(row, ["stop_price", "target_price", "entry_fee", "mark_price", "unrealized_pnl"], optionalMoney)
    && everyField(row, ["mark_at", "opened_at"], optionalStamp) && optionalText(row.source_id))
    && value.fills.every((row) => record(row) && everyField(row, ["id", "agent_code", "symbol"], text)
      && (row.side === "buy" || row.side === "sell") && everyField(row, ["quantity", "price"], decimal)
      && everyField(row, ["fee", "realized_pnl"], optionalMoney)
      && everyField(row, ["bar_at", "created_at"], optionalStamp) && everyField(row, ["reason", "source_id"], optionalText))
    && value.analyses.every((row) => record(row) && text(row.agent_code) && text(row.summary)
      && everyField(row, ["symbol", "timeframe", "source_id"], optionalText)
      && everyField(row, ["data_at", "created_at"], optionalStamp)
      && ["watching", "eligible", "rejected", "unavailable"].includes(String(row.status)) && record(row.details))
    && value.desks.every((row) => record(row) && text(row.agent_code)
      && ["idle", "running", "blocked", "paused", "failed"].includes(String(row.state))
      && everyField(row, ["job_kind", "source_id", "block_reason", "latest_result_id", "latest_summary"], optionalText)
      && everyField(row, ["heartbeat_at", "last_success_at", "next_run_at", "data_at"], optionalStamp)
      && typeof row.interval_seconds === "number" && Number.isFinite(row.interval_seconds) && row.interval_seconds >= 0)
    && value.events.every((row) => record(row) && everyField(row, ["id", "agent_code", "event_type", "summary"], text)
      && stamp(row.occurred_at) && record(row.details));
}

export function money(value: string | null | undefined): string {
  if (value === null || value === undefined || !decimal(value)) return "Unavailable";
  return new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(Number(value));
}

export function percentage(value: string | null | undefined): string {
  if (value === null || value === undefined || !decimal(value)) return "Unavailable";
  return new Intl.NumberFormat("en-US", { style: "percent", maximumFractionDigits: 2 }).format(Number(value));
}

export function readable(value: string | null | undefined): string {
  if (!value) return "Not available";
  return value.replace(/[_-]/g, " ").replace(/^./, (letter) => letter.toUpperCase());
}

export function dateLabel(value: string | null | undefined): string {
  if (!value || !stamp(value)) return "Not recorded";
  return new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeStyle: "short", timeZone: "America/New_York" }).format(new Date(value)) + " ET";
}

export const DESK_NAMES: Record<string, string> = {
  "SUPERVISOR-01": "Roads", "DAY-01": "Dayvid", "STOCK-01": "Vex", "CRYPTO-01": "Nyx",
  "DEFI-01": "Cipher", "ETF-01": "Lyra", "RESEARCH-01": "Astra", "RISK-01": "Aegis",
  "TREASURY-01": "Midas", "FUTURES-01": "Futures",
};

export function snapshotCurrent(data: PaperOperations | null, status: string, now: number): boolean {
  if (!data || status !== "ready") return false;
  const age = now - Date.parse(data.generated_at);
  return age >= -60_000 && age <= 75_000;
}

export function workerCurrent(data: PaperOperations | null, status: string, now: number): boolean {
  return snapshotCurrent(data, status, now) && data?.enabled === true && data.worker.fresh === true && data.worker.heartbeat_at !== null;
}
