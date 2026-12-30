import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ModelReadiness, modelReadiness } from "./ModelReadiness";
import type { Flags } from "./types";

const NOW = Date.parse("2026-12-30T17:30:00Z");
const flags: Flags = {
  flags: { live_execution: false }, realtime: "not_configured", model: "connected", language: "en", note: "Recorded verification.",
  model_last_verified_at: new Date(NOW).toISOString(), model_error_class: null,
};

afterEach(() => { cleanup(); vi.useRealTimers(); });

describe("Claude communication readiness", () => {
  it("shows all supported provider states without treating presence of a key as connection", () => {
    expect(modelReadiness(flags, NOW)).toBe("Connected");
    expect(modelReadiness({ ...flags, model: "not_configured" }, NOW)).toBe("Not configured");
    expect(modelReadiness({ ...flags, model: "disconnected", model_error_class: "authentication_failed" }, NOW)).toBe("Disconnected");
    expect(modelReadiness({ ...flags, model: "disconnected", model_error_class: "verification_expired" }, NOW)).toBe("Not recently checked");
    expect(modelReadiness(null, NOW)).toBe("Readiness unavailable");
    expect(modelReadiness({ ...flags, model_last_verified_at: null }, NOW)).toBe("Not recently checked");
    expect(modelReadiness(flags, NOW - 1)).toBe("Not recently checked");
  });

  it("ages out connected verification and keeps the last verified time as evidence", () => {
    vi.useFakeTimers(); vi.setSystemTime(NOW);
    render(<ModelReadiness flags={flags} />);
    expect(screen.getByText("Connected")).toBeInTheDocument();
    expect(screen.getByText(/Last verified/)).toBeInTheDocument();
    act(() => { vi.advanceTimersByTime(15 * 60_000 + 15_000); });
    expect(screen.getByText("Not recently checked")).toBeInTheDocument();
    expect(screen.queryByText("Connected")).not.toBeInTheDocument();
  });

  it("labels expired provider evidence without claiming a rejected connection", () => {
    render(<ModelReadiness flags={{ ...flags, model: "disconnected", model_error_class: "verification_expired" }} />);
    expect(screen.getByText("Not recently checked")).toBeInTheDocument();
    expect(screen.queryByText("Disconnected")).not.toBeInTheDocument();
    expect(screen.getByText(/Last verified/)).toBeInTheDocument();
  });
});
