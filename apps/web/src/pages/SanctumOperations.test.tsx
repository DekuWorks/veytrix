import { act, cleanup, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { apiGet } from "../api/client";
import { AGENT_CODES } from "../api/types";
import { operationsFixture } from "../paper/operations.fixture";
import { SHOTS, VIEW_STORAGE_KEY } from "../sanctum/viewPreference";
import { SanctumPage } from "./SanctumPage";

vi.mock("../api/client", () => ({ apiGet: vi.fn(), apiPost: vi.fn() }));
vi.mock("../comms/useComms", () => ({
  useComms: () => ({
    feed: [{ message_id: "intro", sender_name: "Nyx", sender_id: "CRYPTO-01",
      content: "I'm available for paper research. This is a stored introduction.", origin: "tool_verified",
      timestamp: "2026-12-30T14:47:00Z" }],
    frame: { speech: {}, gather: [] }, available: true, realtime: "not_configured",
    notice: null, ingest: vi.fn(), speakLast: vi.fn(),
  }),
}));

const NOW = Date.parse("2026-12-30T15:30:00Z");
let operations = operationsFixture(NOW);
let language = { claude: "disconnected", connected: false, speech_origin: "simulated", alpaca_paper: "disconnected" };

function value(label: string, region = "status") {
  const scope = region === "connections"
    ? screen.getByRole("region", { name: "Connections and trading" })
    : screen.getByRole("complementary", { name: "Workspace status" });
  return within(scope).getByText(label, { selector: "dt" }).parentElement!.querySelector("dd")!;
}

async function show() {
  await act(async () => { render(<MemoryRouter><SanctumPage /></MemoryRouter>); });
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(NOW);
  window.localStorage.clear();
  window.localStorage.setItem(VIEW_STORAGE_KEY, JSON.stringify({ rail: "activity", camera: "sky", shot: SHOTS.sky }));
  operations = operationsFixture(NOW);
  operations.desks = AGENT_CODES.map((agent_code, index) => ({ ...operations.desks[0], agent_code, state: index < 2 ? "running" : "idle" }));
  language = { claude: "disconnected", connected: false, speech_origin: "simulated", alpaca_paper: "disconnected" };
  vi.mocked(apiGet).mockImplementation((path) => {
    if (path === "/api/v1/paper/operations") return Promise.resolve(structuredClone(operations));
    if (path === "/api/v1/inference/language") return Promise.resolve({ ...language });
    if (path === "/api/v1/system/status") return Promise.resolve({ status: "ok", database: "up", trading_mode: "paper", live_broker: "disabled" });
    if (path === "/api/v1/agents") return Promise.resolve({
      agents: AGENT_CODES.map((code) => ({ code, display_name: code, desk: "research", status: "enabled",
        paper_only: true, can_submit_orders: false, can_sign: false, can_transfer_funds: false, holds_credentials: false, permission_effect: "deny" })),
      source: "local_registry", trading_rights: "denied", execution_permitted: false, order_submitted: false,
    });
    if (path === "/api/v1/comms/presence") return Promise.resolve({ agents: [] });
    if (path === "/api/v1/comms/tasks") return Promise.resolve({ tasks: [] });
    if (path === "/api/v1/audit/log") return Promise.resolve({ events: [] });
    if (path === "/api/v1/inference/posture") return Promise.resolve({ personas: {} });
    return Promise.reject(new Error("unavailable"));
  });
});

afterEach(() => { cleanup(); window.localStorage.clear(); vi.useRealTimers(); });

describe("Sanctum operational integration", () => {
  it("uses real scheduler coverage and event results even when old research-task lists are empty", async () => {
    await show();
    expect(value("Scheduled desks")).toHaveTextContent("10");
    expect(value("Jobs running")).toHaveTextContent("2");
    expect(value("Registered desks")).toHaveTextContent("10");
    expect(value("Recent work events")).toHaveTextContent("1");
    expect(screen.getAllByText(operations.events[0].summary).length).toBeGreaterThan(0);
    expect(screen.queryByText(/stored introduction/)).not.toBeInTheDocument();
    expect(screen.queryByText(/I'm available for paper research/)).not.toBeInTheDocument();
  });

  it("shows scheduled idle jobs as idle rather than fabricating running tasks", async () => {
    operations.desks.forEach((desk) => { desk.state = "idle"; });
    await show();
    expect(value("Scheduled desks")).toHaveTextContent("10");
    expect(value("Jobs running")).toHaveTextContent("0");
    expect(screen.getByText(/Running counts jobs executing now/)).toBeInTheDocument();
  });

  it("keeps app provider readiness separate from an active internal simulation", async () => {
    language.claude = "connected"; language.connected = true; language.speech_origin = "scripted";
    await show();
    expect(value("Claude", "connections")).toHaveTextContent("connected");
    expect(value("Model speech", "connections")).toHaveTextContent("Scripted fallback");
    expect(value("Alpaca paper broker", "connections")).toHaveTextContent("disconnected");
    expect(value("Internal simulation", "connections")).toHaveTextContent("Worker connected");
    expect(screen.queryByText("AI generated")).not.toBeInTheDocument();
  });

  it("shows real generated speech only when the deployed provider confirms it", async () => {
    language.claude = "connected"; language.connected = true; language.speech_origin = "model_generated";
    language.alpaca_paper = "connected";
    operations.account!.paused = true;
    await show();
    expect(value("Model speech", "connections")).toHaveTextContent("AI generated");
    expect(value("Alpaca paper broker", "connections")).toHaveTextContent("connected");
    expect(value("Internal simulation", "connections")).toHaveTextContent("Entries paused");
    expect(screen.getByText(/protective exits/)).toBeInTheDocument();
  });

  it("does not display cached running counts once the worker heartbeat is stale", async () => {
    operations.worker.fresh = false;
    await show();
    expect(value("Jobs running")).toHaveTextContent("Unconfirmed");
    expect(value("Scheduled desks")).toHaveTextContent("10");
    expect(value("Internal simulation", "connections")).toHaveTextContent("Worker pending");
    expect(screen.getByText("Worker heartbeat stale")).toBeInTheDocument();
  });

  it("does not present an old account pause state as confirmed current status", async () => {
    operations.generated_at = new Date(NOW - 80_000).toISOString();
    operations.account!.paused = true;
    await show();
    expect(value("Internal simulation", "connections")).toHaveTextContent("Status unconfirmed");
    expect(value("Jobs running")).toHaveTextContent("Unconfirmed");
    expect(screen.getByText(/last recorded snapshot/)).toBeInTheDocument();
  });
});
