/** Test-only records. This module is never imported by application code. */
import type { PaperOperations } from "./operations";

export function operationsFixture(now = Date.now()): PaperOperations {
  const at = new Date(now).toISOString();
  return {
    mode: "internal_paper", enabled: true, live_execution: false, order_submitted: false,
    generated_at: at, worker: { heartbeat_at: at, fresh: true },
    account: {
      starting_cash: "10000", cash: "9499", realized_pnl: "12.50", fees: "1", market_value: "510",
      unrealized_pnl: "9", equity: "10009", marks_fresh: true, pnl_available: true,
      pnl_unavailable_reason: null, paused: false, updated_at: at,
      policy: { risk_fraction: "0.005", max_position_fraction: "0.1", max_gross_fraction: "0.3",
        daily_loss_fraction: "0.02", weekly_loss_fraction: "0.05", fee_bps: "10", slippage_bps: "5" },
    },
    positions: [{ id: "position-test", agent_code: "CRYPTO-01", symbol: "BTC/USD", quantity: "0.01",
      entry_price: "50000", stop_price: "49000", target_price: "52000", entry_fee: "1",
      mark_price: "51000", mark_at: at, opened_at: at, source_id: "alpaca-crypto-us", unrealized_pnl: "9" }],
    fills: [{ id: "fill-test", agent_code: "CRYPTO-01", symbol: "BTC/USD", side: "buy", quantity: "0.01",
      price: "50000", fee: "1", realized_pnl: "0", reason: "test_setup", source_id: "alpaca-crypto-us",
      bar_at: at, created_at: at }],
    analyses: [{ agent_code: "CRYPTO-01", symbol: "BTC/USD", timeframe: "5m", source_id: "alpaca-crypto-us",
      data_at: at, created_at: at, status: "watching", summary: "BTC closed above the prior range; awaiting confirmation.",
      details: { entry: "50000", stop: "49000", target: "52000", support: "49000", resistance: "51000",
        trend: "up", risk_reward: "2", experimental: true, strategy_id: "test-five-minute" } }],
    desks: [{ agent_code: "CRYPTO-01", job_kind: "crypto_analysis", state: "running", heartbeat_at: at,
      last_success_at: at, next_run_at: new Date(now + 60_000).toISOString(), interval_seconds: 60,
      source_id: "alpaca-crypto-us", data_at: at, block_reason: null, latest_result_id: "analysis-test",
      latest_summary: "Checked three supported crypto instruments." },
    { agent_code: "STOCK-01", job_kind: "equity_analysis", state: "blocked", heartbeat_at: at,
      last_success_at: null, next_run_at: null, interval_seconds: 300, source_id: null, data_at: null,
      block_reason: "market_data_credentials_missing", latest_result_id: null, latest_summary: null }],
    events: [{ id: "event-test", agent_code: "CRYPTO-01", event_type: "scan_completed", occurred_at: at,
      summary: "Crypto scan completed: three instruments checked, no new simulation opened.", details: {} }],
  };
}
