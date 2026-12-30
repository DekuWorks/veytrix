import { act, cleanup, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { apiGet } from "../api/client";
import { SanctumPage } from "./SanctumPage";

vi.mock("../api/client", () => ({ apiGet: vi.fn(), apiPost: vi.fn(), apiPatch: vi.fn() }));
vi.mock("../comms/useComms", () => ({
  useComms: () => ({
    feed: [], frame: { speech: {}, gather: [] }, available: false,
    realtime: "not_configured", notice: null, ingest: vi.fn(), speakLast: vi.fn(),
  }),
}));

const SYSTEM = { status: "ok", database: "up", trading_mode: "paper", live_broker: "disabled" };
const LANGUAGE = { claude: "connected", connected: true, speech_origin: "model_generated", alpaca_paper: "connected" };
const NEVER = new Promise<never>(() => undefined);

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((accept) => { resolve = accept; });
  return { promise, resolve };
}

async function show() {
  let shown!: ReturnType<typeof render>;
  await act(async () => { shown = render(<MemoryRouter><SanctumPage /></MemoryRouter>); });
  return shown;
}

function value(label: string) {
  const panel = screen.getByRole("region", { name: "Connections and trading" });
  return within(panel).getByText(label, { selector: "dt" }).parentElement?.querySelector("dd");
}

beforeEach(() => {
  vi.useFakeTimers();
  window.localStorage.clear();
  vi.mocked(apiGet).mockReset();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  window.localStorage.clear();
});

describe("Sanctum connection freshness", () => {
  it("distinguishes expired Claude verification from a rejected provider connection", async () => {
    let expired = true;
    vi.mocked(apiGet).mockImplementation((path) => {
      if (path === "/api/v1/system/status") return Promise.resolve(SYSTEM);
      if (path === "/api/v1/inference/language") return Promise.resolve({
        ...LANGUAGE, claude: "disconnected", connected: false, speech_origin: "simulated",
        error_class: expired ? "verification_expired" : "authentication_failed",
      });
      return Promise.reject(new Error("unavailable"));
    });
    await show();
    expect(value("Claude")).toHaveTextContent("Not recently checked");
    expired = false;
    await act(async () => { vi.advanceTimersByTime(30_000); });
    expect(value("Claude")).toHaveTextContent("disconnected");
  });

  it("refreshes platform and provider status after an outage", async () => {
    let offline = false;
    vi.mocked(apiGet).mockImplementation((path) => {
      if (offline) return Promise.reject(new Error("offline"));
      if (path === "/api/v1/system/status") return Promise.resolve(SYSTEM);
      if (path === "/api/v1/inference/language") return Promise.resolve(LANGUAGE);
      return Promise.reject(new Error("unavailable"));
    });
    await show();
    expect(value("Platform")).toHaveTextContent("Online");
    expect(value("Claude")).toHaveTextContent("connected");
    offline = true;
    await act(async () => { vi.advanceTimersByTime(30_000); });
    expect(value("Platform")).toHaveTextContent("Unavailable");
    expect(value("Claude")).toHaveTextContent("unavailable");
    expect(value("Trading mode")).toHaveTextContent("unknown");
  });

  it("expires stale green states after ten seconds even when a transport ignores abort", async () => {
    let stalled = false;
    const signals: AbortSignal[] = [];
    vi.mocked(apiGet).mockImplementation((path, options) => {
      if (path === "/api/v1/system/status" || path === "/api/v1/inference/language") {
        if (stalled) {
          signals.push(options!.signal!);
          return NEVER;
        }
        return Promise.resolve(path.endsWith("status") ? SYSTEM : LANGUAGE);
      }
      return Promise.reject(new Error("unavailable"));
    });
    await show();
    stalled = true;
    await act(async () => { vi.advanceTimersByTime(30_000); });
    expect(value("Platform")).toHaveTextContent("Online");
    await act(async () => { vi.advanceTimersByTime(10_000); });
    expect(signals).toHaveLength(2);
    expect(signals.every((signal) => signal.aborted)).toBe(true);
    expect(value("Platform")).toHaveTextContent("Unavailable");
    expect(value("Claude")).toHaveTextContent("unavailable");
  });

  it("keeps a confirmed platform online when only the provider check times out", async () => {
    vi.mocked(apiGet).mockImplementation((path) => {
      if (path === "/api/v1/system/status") return Promise.resolve(SYSTEM);
      if (path === "/api/v1/inference/language") return NEVER;
      return Promise.reject(new Error("unavailable"));
    });
    await show();
    await act(async () => { vi.advanceTimersByTime(10_000); });
    expect(value("Platform")).toHaveTextContent("Online");
    expect(value("Claude")).toHaveTextContent("unavailable");
    expect(value("Alpaca paper broker")).toHaveTextContent("unavailable");
  });

  it("does not let a superseded success overwrite a newer failed check", async () => {
    const oldPlatform = deferred<typeof SYSTEM>();
    const oldProvider = deferred<typeof LANGUAGE>();
    let first = true;
    vi.mocked(apiGet).mockImplementation((path) => {
      if (first && path === "/api/v1/system/status") return oldPlatform.promise;
      if (first && path === "/api/v1/inference/language") return oldProvider.promise;
      return Promise.reject(new Error("offline"));
    });
    await show();
    first = false;
    await act(async () => { window.dispatchEvent(new Event("focus")); });
    expect(value("Platform")).toHaveTextContent("Unavailable");
    await act(async () => { oldPlatform.resolve(SYSTEM); oldProvider.resolve(LANGUAGE); });
    expect(value("Platform")).toHaveTextContent("Unavailable");
    expect(value("Claude")).toHaveTextContent("unavailable");
  });

  it("ignores results that arrive after the deadline and cancels requests on unmount", async () => {
    const platform = deferred<typeof SYSTEM>();
    const provider = deferred<typeof LANGUAGE>();
    const signals: AbortSignal[] = [];
    vi.mocked(apiGet).mockImplementation((path, options) => {
      if (path === "/api/v1/system/status" || path === "/api/v1/inference/language") {
        signals.push(options!.signal!);
        return path.endsWith("status") ? platform.promise : provider.promise;
      }
      return Promise.reject(new Error("offline"));
    });
    const page = await show();
    await act(async () => { vi.advanceTimersByTime(10_000); });
    await act(async () => { platform.resolve(SYSTEM); provider.resolve(LANGUAGE); });
    expect(value("Platform")).toHaveTextContent("Unavailable");
    expect(value("Claude")).toHaveTextContent("unavailable");
    await act(async () => { window.dispatchEvent(new Event("focus")); });
    page.unmount();
    expect(signals.every((signal) => signal.aborted)).toBe(true);
  });
});
