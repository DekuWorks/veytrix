import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { apiGet } from "../api/client";
import type { Mac01ScheduleResponse } from "../api/types";
import { AppRoutes } from "../App";

vi.mock("../api/client", () => ({
  apiGet: vi.fn(),
  apiPost: vi.fn(),
}));

const schedule: Mac01ScheduleResponse = {
  strategy: "mac-01",
  timezone: "America/New_York",
  run_clock: "09:35",
  delay_after_open_minutes: 5,
  calendar: "not_read",
  next_session: "unknown",
  running: false,
  process: "absent",
  submit_flag: false,
  can_start: false,
  config_valid: true,
  config_mode: "paper",
  config_submit_orders: false,
  config_live_enabled: false,
  alpaca_called: false,
  execution_permitted: false,
  order_submitted: false,
  order_route: "absent",
  source: "local_config",
  note: "The API does not start the scheduler and does not read the Alpaca calendar.",
  daemon: { process: "absent", fresh: false, checked_at: null, state: null, connected: false,
    submission_enabled: false, dry_run: null, owner_paused: null, strategy_paused: false,
    next_run_at: null, block_reason: "not_observed" },
};

function renderPage() {
  render(
    <MemoryRouter initialEntries={["/scheduler"]}>
      <AppRoutes />
    </MemoryRouter>,
  );
}

function processValue() {
  return screen.getByText("Process", { selector: "dt" }).parentElement?.querySelector("dd");
}

describe("scheduler page", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockReset();
  });
  afterEach(() => { cleanup(); vi.useRealTimers(); });

  it("shows a stopped clock and no start control", async () => {
    vi.mocked(apiGet).mockResolvedValue(schedule);
    renderPage();

    expect(await screen.findByRole("heading", { name: "Scheduler" })).toBeInTheDocument();
    expect(screen.getByText("09:35 America/New_York")).toBeInTheDocument();
    expect(screen.getByText("not_read")).toBeInTheDocument();
    expect(screen.getByText("unknown")).toBeInTheDocument();
    expect(processValue()).toHaveTextContent("Not observed");
    expect(screen.getByRole("link", { name: "Scheduler" })).toHaveAttribute("href", "/scheduler");
    expect(screen.queryByRole("button", { name: /start|submit|schedule/i })).not.toBeInTheDocument();
    expect(vi.mocked(apiGet)).toHaveBeenCalledWith("/api/v1/strategies/mac-01/schedule", expect.objectContaining({ signal: expect.any(AbortSignal) }));
  });

  it("does not invent a running process when the read fails", async () => {
    vi.mocked(apiGet).mockRejectedValue(new Error("down"));
    renderPage();

    expect(
      await screen.findByText("Scheduler status is unavailable. No run was started."),
    ).toBeInTheDocument();
    expect(screen.queryByText("09:35 America/New_York")).not.toBeInTheDocument();
  });

  it("hides a payload that says the scheduler can start", async () => {
    vi.mocked(apiGet).mockResolvedValue({ ...schedule, can_start: true });
    renderPage();

    expect(
      await screen.findByText("Scheduler status is unavailable. No run was started."),
    ).toBeInTheDocument();
    expect(screen.queryByText("09:35 America/New_York")).not.toBeInTheDocument();
  });

  it("accepts an observed daemon and refreshes a later shared-pause state", async () => {
    vi.useFakeTimers(); vi.setSystemTime("2026-12-30T17:30:00Z");
    const observed: Mac01ScheduleResponse = {
      ...schedule, running: true, process: "running", submit_flag: true, source: "daemon_status",
      calendar: "daemon_observed", next_session: "2026-12-31",
      daemon: { process: "running", fresh: true, checked_at: new Date().toISOString(), state: "connected",
        connected: true, submission_enabled: true, dry_run: false, owner_paused: false, strategy_paused: false,
        next_run_at: "2026-12-31T14:35:00Z", block_reason: null },
    };
    vi.mocked(apiGet).mockResolvedValue(observed);
    await act(async () => { renderPage(); });
    expect(screen.getByText("Ready for eligible signals")).toBeInTheDocument();
    expect(screen.getByText("Running · fresh heartbeat")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /start|submit|schedule/i })).not.toBeInTheDocument();
    vi.mocked(apiGet).mockResolvedValue({ ...observed, daemon: { ...observed.daemon!, owner_paused: true, submission_enabled: false, block_reason: "owner_paused" } });
    await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
    expect(screen.getByText("Paused")).toBeInTheDocument();
    expect(screen.queryByText("Ready for eligible signals")).not.toBeInTheDocument();
  });

  it("times out a hung read and ignores its late response", async () => {
    vi.useFakeTimers();
    let resolve!: (value: unknown) => void;
    vi.mocked(apiGet).mockReturnValue(new Promise((accept) => { resolve = accept; }));
    await act(async () => { renderPage(); });
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
    expect(screen.getByText("Scheduler status is unavailable. No run was started.")).toBeInTheDocument();
    await act(async () => { resolve(schedule); });
    expect(screen.queryByText("09:35 America/New_York")).not.toBeInTheDocument();
    vi.mocked(apiGet).mockResolvedValue(schedule);
    await act(async () => { fireEvent.focus(window); });
    expect(processValue()).toHaveTextContent("Not observed");
  });
});
