import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { apiGet, apiPost } from "../api/client";
import { PaperAccountPanel, PaperAnalysisCards, PaperDeskCards, PaperOperationsHeader, PaperWorkEvents } from "./PaperOperations";
import { isPaperOperations, workerCurrent, type PaperOperations } from "./operations";
import { operationsFixture } from "./operations.fixture";
import { PAPER_OPERATIONS_PATH, usePaperOperations, type PaperOperationsModel } from "./usePaperOperations";

vi.mock("../api/client", () => ({ apiGet: vi.fn(), apiPost: vi.fn() }));

const NOW = Date.parse("2026-12-30T15:30:00Z");
const NEVER = new Promise<never>(() => undefined);

function model(data: PaperOperations | null, overrides: Partial<PaperOperationsModel> = {}): PaperOperationsModel {
  return { data, status: "ready", refreshing: false, controlPending: false, controlNote: null,
    now: NOW, refresh: vi.fn(), setPaused: vi.fn(), ...overrides };
}

function metric(label: string) {
  return screen.getAllByText(label, { selector: "dt" })[0].parentElement!.querySelector("dd")!;
}

function LiveAccount() {
  return <PaperAccountPanel model={usePaperOperations()} />;
}

async function showLive() {
  await act(async () => { render(<LiveAccount />); });
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((accept) => { resolve = accept; });
  return { promise, resolve };
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(NOW);
  vi.mocked(apiGet).mockReset();
  vi.mocked(apiPost).mockReset();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("paper operations display contract", () => {
  it("accepts empty initialization and rejects live modes or malformed financial values", () => {
    const valid = operationsFixture(NOW);
    expect(isPaperOperations(valid)).toBe(true);
    expect(isPaperOperations({ ...valid, account: null, positions: [], fills: [], analyses: [], desks: [], events: [] })).toBe(true);
    expect(isPaperOperations({ ...valid, live_execution: true })).toBe(false);
    expect(isPaperOperations({ ...valid, order_submitted: true })).toBe(false);
    expect(isPaperOperations({ ...valid, mode: "alpaca_paper" })).toBe(false);
    expect(isPaperOperations({ ...valid, account: { ...valid.account, equity: "NaN" } })).toBe(false);
    expect(isPaperOperations({ ...valid, positions: [{ ...valid.positions[0], quantity: "Infinity" }] })).toBe(false);
  });

  it("shows an internal virtual account with separate positions and persisted fills", () => {
    render(<PaperAccountPanel model={model(operationsFixture(NOW))} />);
    expect(screen.getByRole("heading", { name: "Simulated account" })).toBeInTheDocument();
    expect(screen.getByText(/separate from any connected brokerage account/)).toBeInTheDocument();
    expect(metric("Account equity")).toHaveTextContent("$10,009.00");
    expect(metric("Virtual cash")).toHaveTextContent("$9,499.00");
    expect(screen.getByRole("heading", { name: "Simulated positions" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Simulated fill history" })).toHaveTextContent("0.01");
    expect(screen.getByText(/Starting virtual balance \$10,000.00/)).toBeInTheDocument();
    expect(screen.getByText("Simulation policy")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Pause simulation" })).toHaveAccessibleDescription(/Shared paper pause blocks all MAC-01 cycles, including sells/);
    expect(screen.getByText(/In the separate internal simulated account, it blocks new entries while protective exits continue/)).toBeInTheDocument();
  });

  it("does not turn missing or disallowed P&L into zero", () => {
    const data = operationsFixture(NOW);
    data.account = { ...data.account!, pnl_available: false, equity: null, market_value: null, unrealized_pnl: null,
      realized_pnl: null, pnl_unavailable_reason: "valuation_source_unavailable" };
    render(<PaperAccountPanel model={model(data)} />);
    for (const label of ["Account equity", "Open market value", "Unrealized P&L", "Realized P&L"]) {
      expect(metric(label)).toHaveTextContent("Unavailable");
      expect(metric(label)).not.toHaveTextContent("$0.00");
    }
    expect(screen.getByText(/Valuation source unavailable/)).toBeInTheDocument();
    expect(metric("Virtual cash")).toHaveTextContent("$9,499.00");
  });

  it("hides current valuations when marks are stale even if stale numbers remain in the payload", () => {
    const data = operationsFixture(NOW);
    data.account!.marks_fresh = false;
    render(<PaperAccountPanel model={model(data)} />);
    expect(metric("Account equity")).toHaveTextContent("Unavailable");
    expect(metric("Unrealized P&L")).toHaveTextContent("Unavailable");
    expect(metric("Latest mark")).toHaveTextContent("Unavailable");
    expect(metric("Realized P&L")).toHaveTextContent("$12.50");
    expect(screen.getByText(/Current marks are unavailable or stale/)).toBeInTheDocument();
  });

  it("keeps worker freshness separate from account pause and job outcomes", () => {
    const data = operationsFixture(NOW);
    data.account!.paused = true;
    data.worker.fresh = false;
    render(<MemoryRouter><PaperOperationsHeader model={model(data)} controls /><PaperDeskCards model={model(data)} /></MemoryRouter>);
    expect(screen.getByText("Worker heartbeat stale")).toBeInTheDocument();
    expect(screen.getByText("Account paused")).toBeInTheDocument();
    expect(metric("Jobs running")).toHaveTextContent("Unconfirmed");
    expect(screen.getAllByText("Status unconfirmed")).toHaveLength(2);
    expect(screen.getByText(/Market data credentials missing/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Resume simulation" })).toBeEnabled();
  });

  it("shows automatic entry holds separately from owner pause and rejects unbalanced totals", () => {
    const data = operationsFixture(NOW);
    data.account!.reconciliation_ok = false;
    data.account!.risk = { halted: true, reason: "ledger_mismatch", exposure: null, daily_drawdown: null, weekly_drawdown: null };
    expect(isPaperOperations(data)).toBe(true);
    render(<PaperAccountPanel model={model(data)} />);
    expect(screen.getByText("New entries on hold")).toBeInTheDocument();
    expect(screen.getByText(/New simulated entries are on hold: Ledger mismatch/)).toBeInTheDocument();
    expect(screen.queryByText("Account paused")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Pause simulation" })).toBeEnabled();
    for (const label of ["Account equity", "Virtual cash", "Open market value", "Unrealized P&L", "Realized P&L", "Simulated fees"]) {
      expect(metric(label)).toHaveTextContent("Unavailable");
    }
    expect(screen.getByText(/Ledger reconciliation failed/)).toBeInTheDocument();
  });

  it("expires old snapshots and refuses future-dated status claims", () => {
    expect(workerCurrent(operationsFixture(NOW - 80_000), "ready", NOW)).toBe(false);
    expect(workerCurrent(operationsFixture(NOW + 80_000), "ready", NOW)).toBe(false);
    expect(workerCurrent(operationsFixture(NOW), "stale", NOW)).toBe(false);
    expect(workerCurrent({ ...operationsFixture(NOW), enabled: false }, "ready", NOW)).toBe(false);
    render(<PaperOperationsHeader model={model(operationsFixture(NOW - 80_000))} controls />);
    expect(screen.getByText("Snapshot out of date")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Pause simulation" })).toBeDisabled();
  });

  it("renders actual work results with source/timeframe and no invented forex analysis", () => {
    const data = operationsFixture(NOW);
    render(<><PaperWorkEvents model={model(data)} /><PaperAnalysisCards model={model(data)} symbol="BTC-USD" /></>);
    expect(screen.getByText(data.events[0].summary)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "BTC/USD · 5m" })).toBeInTheDocument();
    expect(metric("Support")).toHaveTextContent("$49,000.00");
    expect(metric("Reward / risk")).toHaveTextContent("2×");
    expect(screen.getByText(/Alpaca crypto · US feed/)).toBeInTheDocument();
    expect(screen.queryByText(/EUR.?USD/)).not.toBeInTheDocument();
    expect(screen.queryByText(/I'm available for paper research/)).not.toBeInTheDocument();
  });

  it("separates an empty ledger from an unavailable operations request", () => {
    const empty = operationsFixture(NOW);
    empty.positions = []; empty.fills = []; empty.events = [];
    const shown = render(<PaperAccountPanel model={model(empty)} />);
    expect(screen.getByText("No simulated positions are open.")).toBeInTheDocument();
    shown.rerender(<PaperAccountPanel model={model(null, { status: "error" })} />);
    expect(screen.getByText(/Paper operations are unavailable/)).toBeInTheDocument();
    expect(screen.queryByText("No simulated positions are open.")).not.toBeInTheDocument();
  });
});

describe("paper operations requests and controls", () => {
  it("pauses and resumes only the internal account, with confirmation from the API", async () => {
    let paused = false;
    vi.mocked(apiGet).mockImplementation(() => {
      const data = operationsFixture(Date.now()); data.account!.paused = paused;
      return Promise.resolve(data);
    });
    vi.mocked(apiPost).mockImplementation((_path, body) => {
      paused = (body as { paused: boolean }).paused;
      return Promise.resolve({ paused, mode: "internal_paper", live_execution: false });
    });
    await showLive();
    const pause = screen.getByRole("button", { name: "Pause simulation" });
    pause.focus();
    await act(async () => { fireEvent.click(pause); });
    expect(apiPost).toHaveBeenLastCalledWith("/api/v1/paper/control", { paused: true }, expect.objectContaining({ signal: expect.any(AbortSignal) }));
    expect(screen.getByText("Account paused")).toBeInTheDocument();
    expect(screen.getByText("Simulated account paused.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Resume simulation" })).toHaveFocus();
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Resume simulation" })); });
    expect(apiPost).toHaveBeenLastCalledWith("/api/v1/paper/control", { paused: false }, expect.objectContaining({ signal: expect.any(AbortSignal) }));
    expect(screen.getByText("Account open")).toBeInTheDocument();
    expect(apiPost).toHaveBeenCalledTimes(2);
  });

  it("prevents repeated writes while a control request is in flight", async () => {
    vi.mocked(apiGet).mockResolvedValue(operationsFixture(NOW));
    vi.mocked(apiPost).mockReturnValue(NEVER);
    await showLive();
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Pause simulation" })); });
    const pending = screen.getByRole("button", { name: "Updating account…" });
    expect(pending).toHaveAttribute("aria-disabled", "true");
    fireEvent.click(pending);
    expect(apiPost).toHaveBeenCalledTimes(1);
    const refresh = screen.getByRole("button", { name: "Refresh operations" });
    expect(refresh).toHaveAttribute("aria-disabled", "true");
    fireEvent.click(refresh);
    expect(apiGet).toHaveBeenCalledTimes(1);
  });

  it("does not automatically retry an ambiguous write and reads back the actual account state", async () => {
    let paused = false;
    vi.mocked(apiGet).mockImplementation(() => {
      const data = operationsFixture(Date.now()); data.account!.paused = paused;
      return Promise.resolve(data);
    });
    vi.mocked(apiPost).mockImplementation(() => { paused = true; return NEVER; });
    await showLive();
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Pause simulation" })); });
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
    expect(apiPost).toHaveBeenCalledTimes(1);
    expect(screen.getByText(/account change could not be confirmed/)).toBeInTheDocument();
    expect(screen.getByText("Account paused")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Resume simulation" })).toBeEnabled();
  });

  it("rejects a control response claiming real execution and refreshes status", async () => {
    vi.mocked(apiGet).mockResolvedValue(operationsFixture(NOW));
    vi.mocked(apiPost).mockResolvedValue({ paused: true, mode: "internal_paper", live_execution: true });
    await showLive();
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Pause simulation" })); });
    expect(screen.getByText(/account change could not be confirmed/)).toBeInTheDocument();
    expect(screen.queryByText("Simulated account paused.")).not.toBeInTheDocument();
    expect(screen.getByText("Account open")).toBeInTheDocument();
  });

  it("retains a labelled snapshot after polling fails rather than showing an empty account", async () => {
    let outage = false;
    vi.mocked(apiGet).mockImplementation(() => outage ? Promise.reject(new Error("down")) : Promise.resolve(operationsFixture(Date.now())));
    await showLive();
    outage = true;
    await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
    expect(screen.getByText(/last recorded snapshot/)).toBeInTheDocument();
    expect(metric("Jobs running")).toHaveTextContent("Unconfirmed");
    expect(screen.getByRole("heading", { name: "BTC/USD" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Pause simulation" })).toBeDisabled();
  });

  it("times out hung reads and ignores results delivered after abort", async () => {
    const stale = deferred<PaperOperations>();
    let signal: AbortSignal | undefined;
    vi.mocked(apiGet).mockImplementation((_path, options) => { signal = options?.signal; return stale.promise; });
    await showLive();
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
    expect(signal?.aborted).toBe(true);
    expect(screen.getByText(/Paper operations are unavailable/)).toBeInTheDocument();
    await act(async () => { stale.resolve(operationsFixture(Date.now())); });
    expect(screen.queryByText("Worker connected")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Refresh operations" })).toBeEnabled();
  });

  it("ignores an earlier fetch after a newer refresh has failed", async () => {
    const old = deferred<PaperOperations>();
    vi.mocked(apiGet).mockReturnValueOnce(old.promise).mockRejectedValue(new Error("down"));
    await showLive();
    await act(async () => { window.dispatchEvent(new Event("focus")); });
    await act(async () => { old.resolve(operationsFixture(NOW)); });
    expect(screen.getByText(/Paper operations are unavailable/)).toBeInTheDocument();
    expect(screen.queryByText("Worker connected")).not.toBeInTheDocument();
    expect(apiGet).toHaveBeenCalledWith(PAPER_OPERATIONS_PATH, expect.objectContaining({ signal: expect.any(AbortSignal) }));
  });

  it("cancels in-flight reads on unmount", async () => {
    let signal: AbortSignal | undefined;
    vi.mocked(apiGet).mockImplementation((_path, options) => { signal = options?.signal; return NEVER; });
    let shown!: ReturnType<typeof render>;
    await act(async () => { shown = render(<LiveAccount />); });
    shown.unmount();
    expect(signal?.aborted).toBe(true);
  });
});
