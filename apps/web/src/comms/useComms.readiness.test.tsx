import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { getFlags } from "./api";
import { ModelReadiness } from "./ModelReadiness";
import { useComms } from "./useComms";
import type { Flags } from "./types";
import { openCommsChannel } from "../sanctum/realtime";

vi.mock("./api", () => ({ getFlags: vi.fn(), startFloor: vi.fn().mockResolvedValue(undefined),
  loadFeed: vi.fn().mockResolvedValue({ messages: [] }), listConversations: vi.fn().mockResolvedValue([]) }));
vi.mock("../sanctum/realtime", () => ({ openCommsChannel: vi.fn().mockResolvedValue({ mode: "realtime", close: vi.fn() }) }));

const NOW = Date.parse("2026-12-30T17:30:00Z");
const verified: Flags = { flags: {}, realtime: "configured", model: "connected", language: "en", note: "Recorded evidence.",
  model_last_verified_at: new Date(NOW).toISOString(), model_error_class: null };

function Harness() {
  const comms = useComms();
  return <ModelReadiness flags={comms.flags} />;
}

beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(NOW); vi.mocked(getFlags).mockReset(); vi.mocked(openCommsChannel).mockClear(); });
afterEach(() => { cleanup(); vi.useRealTimers(); });

describe("communication readiness polling", () => {
  it("reflects a newer verification failure without reconnecting unchanged realtime configuration", async () => {
    vi.mocked(getFlags).mockResolvedValue(verified);
    await act(async () => { render(<Harness />); });
    expect(screen.getByText("Connected")).toBeInTheDocument();
    vi.mocked(getFlags).mockResolvedValue({ ...verified, model: "disconnected", model_error_class: "provider_unavailable" });
    await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
    expect(screen.getByText("Disconnected")).toBeInTheDocument();
    expect(screen.getByText(/Provider unavailable/)).toBeInTheDocument();
    expect(openCommsChannel).toHaveBeenCalledTimes(1);
  });

  it("clears readiness on a hung read and rejects the late evidence after abort", async () => {
    let resolve!: (flags: Flags) => void;
    vi.mocked(getFlags).mockReturnValue(new Promise((accept) => { resolve = accept; }));
    await act(async () => { render(<Harness />); });
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
    expect(vi.mocked(getFlags).mock.calls[0][0]?.signal?.aborted).toBe(true);
    await act(async () => { resolve(verified); });
    expect(screen.getByText("Readiness unavailable")).toBeInTheDocument();
    expect(screen.queryByText("Connected")).not.toBeInTheDocument();
    vi.mocked(getFlags).mockResolvedValue(verified);
    await act(async () => { fireEvent.focus(window); });
    expect(screen.getByText("Connected")).toBeInTheDocument();
  });
});
