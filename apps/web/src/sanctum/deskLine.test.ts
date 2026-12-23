import { describe, expect, it } from "vitest";
import { deskLineFrom } from "./deskLine";

describe("deskLineFrom", () => {
  it("names the source and date only for a desk with fresh data", () => {
    const line = deskLineFrom([
      {
        agent_code: "STOCK-01",
        state: "active",
        source_id: "alpaca-iex-daily",
        block_reason: null,
        data_at: "2026-12-22T05:00:00+00:00",
      },
      { agent_code: "ETF-01", state: "blocked", source_id: "alpaca-iex-daily", block_reason: "stale_bar", data_at: "2026-12-10T05:00:00+00:00" },
      { agent_code: "CRYPTO-01", state: "failed", block_reason: "coinbase_unavailable" },
    ]);

    expect(line).toBe(
      "CRYPTO-01 is failed (coinbase_unavailable). " +
        "STOCK-01 is active on alpaca-iex-daily data for 2026-12-22. " +
        "ETF-01 is blocked (stale_bar). Paper only. No order is sent.",
    );
  });

  it("says so when nothing has reported", () => {
    expect(deskLineFrom([])).toBe("CRYPTO-01 has not reported. Paper only. No order is sent.");
  });
});
