import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Mac01Daemon } from "../api/types";
import { isPaperDaemon, PaperRunnerStatus, paperRunnerView } from "./PaperRunnerStatus";

const NOW = Date.parse("2026-12-30T17:30:00Z");
const ready: Mac01Daemon = {
  process: "running", fresh: true, checked_at: new Date(NOW).toISOString(),
  state: "connected", connected: true, submission_enabled: true, dry_run: false,
  owner_paused: false, strategy_paused: false, next_run_at: "2026-12-31T14:35:00Z", block_reason: null,
};

afterEach(() => { cleanup(); vi.useRealTimers(); });

describe("paper runner observations", () => {
  it("keeps a fresh running process separate from submission readiness", () => {
    expect(paperRunnerView(ready, NOW)).toMatchObject({ process: "Running · fresh heartbeat", connection: "Connected", readiness: "Ready for eligible signals" });
    expect(paperRunnerView({ ...ready, dry_run: true, submission_enabled: false, block_reason: "dry_run" }, NOW)).toMatchObject({ process: "Running · fresh heartbeat", readiness: "Dry run" });
    expect(paperRunnerView({ ...ready, owner_paused: true }, NOW).readiness).toBe("Paused");
    expect(paperRunnerView({ ...ready, strategy_paused: true }, NOW).readiness).toBe("Paused");
    expect(paperRunnerView({ ...ready, submission_enabled: false, block_reason: "awaiting_daemon_check" }, NOW).readiness).toBe("Blocked");
  });

  it("never treats missing, stale, future or disconnected evidence as ready", () => {
    expect(paperRunnerView(undefined, NOW).readiness).toBe("Unconfirmed");
    expect(paperRunnerView({ ...ready, process: "absent", fresh: false }, NOW).process).toBe("Not observed");
    expect(paperRunnerView({ ...ready, process: "stale", fresh: false }, NOW).readiness).toBe("Unconfirmed");
    expect(paperRunnerView(ready, NOW + 120_001).readiness).toBe("Unconfirmed");
    expect(paperRunnerView(ready, NOW - 1).readiness).toBe("Unconfirmed");
    expect(paperRunnerView({ ...ready, state: "disconnected", connected: false }, NOW)).toMatchObject({ connection: "Disconnected", readiness: "Blocked" });
    expect(paperRunnerView({ ...ready, state: "not_configured", connected: false }, NOW).connection).toBe("Not configured");
    expect(paperRunnerView({ ...ready, owner_paused: null }, NOW).readiness).toBe("Blocked");
    expect(isPaperDaemon({ ...ready, checked_at: "unknown" })).toBe(false);
    expect(isPaperDaemon({ ...ready, process: "live" })).toBe(false);
  });

  it("expires a mounted readiness display and labels the retained schedule as historical", () => {
    vi.useFakeTimers(); vi.setSystemTime(NOW);
    render(<PaperRunnerStatus daemon={ready} />);
    expect(screen.getByText("Ready for eligible signals")).toBeInTheDocument();
    expect(screen.getByText("Next scheduled run")).toBeInTheDocument();
    act(() => { vi.advanceTimersByTime(121_000); });
    expect(screen.getByText("Heartbeat stale")).toBeInTheDocument();
    expect(screen.getByText("Last observed schedule")).toBeInTheDocument();
    expect(screen.queryByText("Ready for eligible signals")).not.toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });
});
