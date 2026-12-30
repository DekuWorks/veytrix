import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { apiGet, apiPost } from "../api/client";
import { AGENT_CODES } from "../api/types";
import { COMPACT_QUERY } from "../sanctum/useCompactLayout";
import { COMPACT_VIEW_STORAGE_KEY, SHOTS, VIEW_STORAGE_KEY } from "../sanctum/viewPreference";
import { SanctumPage } from "./SanctumPage";
import { operationsFixture } from "../paper/operations.fixture";

vi.mock("../api/client", () => ({
  ApiError: class extends Error {},
  errorDetail: () => null,
  apiGet: vi.fn(),
  apiPost: vi.fn(),
  apiPatch: vi.fn(() => Promise.resolve({})),
}));

const matchMedia = window.matchMedia;
let compact = true;
let providersAvailable = true;

const registry = AGENT_CODES.map((code) => ({
  code, display_name: code, desk: "research", status: "enabled", paper_only: true,
  can_submit_orders: false, can_sign: false, can_transfer_funds: false,
  holds_credentials: false, permission_effect: "deny",
}));

function show() {
  return render(<MemoryRouter><SanctumPage /></MemoryRouter>);
}

beforeEach(() => {
  compact = true;
  providersAvailable = true;
  window.localStorage.clear();
  window.matchMedia = vi.fn((query: string) => ({
    matches: query === COMPACT_QUERY && compact, media: query, onchange: null,
    addEventListener: vi.fn(), removeEventListener: vi.fn(), addListener: vi.fn(),
    removeListener: vi.fn(), dispatchEvent: () => false,
  }));
  vi.mocked(apiGet).mockImplementation((path: string) => {
    if (path === "/api/v1/paper/operations") {
      const operations = operationsFixture();
      operations.desks = AGENT_CODES.map((agent_code, index) => ({ ...operations.desks[0], agent_code, state: index === 0 ? "running" : "idle" }));
      return Promise.resolve(operations);
    }
    if (path === "/api/v1/agents") return Promise.resolve({ agents: registry, source: "local_registry", trading_rights: "denied", execution_permitted: false, order_submitted: false });
    if (path === "/api/v1/system/status") return Promise.resolve({ status: "ok", database: "up", trading_mode: "paper", live_broker: "disabled" });
    if (path === "/api/v1/inference/language") return providersAvailable
      ? Promise.resolve({ claude: "connected", connected: true, speech_origin: "model_generated", alpaca_paper: "connected" })
      : Promise.reject(new Error("unavailable"));
    if (path === "/api/v1/comms/presence") return Promise.resolve({ agents: AGENT_CODES.map((agent_code, index) => ({ agent_code, lifecycle: "working", heartbeat_fresh: index < 7 })) });
    if (path === "/api/v1/comms/tasks") return Promise.resolve({ tasks: [{ id: "1", assignee_code: "RISK-01", subject: "Research", status: "running" }, { id: "2", assignee_code: "DAY-01", subject: "Brief", status: "completed" }] });
    if (path.includes("/messages")) return Promise.resolve({ messages: [], has_more: false, next_after_seq: 0 });
    if (path.includes("/tasks")) return Promise.resolve({ tasks: [] });
    if (path.includes("/conversations")) return Promise.resolve({ conversations: [] });
    if (path.includes("/feed")) return Promise.resolve({ messages: [], realtime: "not_configured" });
    if (path.includes("/flags")) return Promise.resolve({ flags: {}, realtime: "not_configured", model: "not_configured" });
    return Promise.reject(new Error("unavailable"));
  });
  vi.mocked(apiPost).mockImplementation((path: string, body: unknown) => {
    if (path === "/api/v1/comms/conversations") {
      const code = (body as { agent_code: string }).agent_code;
      return Promise.resolve({ conversation: { conversation_id: `c-${code}`, kind: "direct", title: code, status: "open", members: [], unread: 0, message_count: 0 } });
    }
    return Promise.resolve({});
  });
});

afterEach(() => {
  cleanup();
  window.matchMedia = matchMedia;
  window.localStorage.clear();
});

describe("compact Sanctum workspace", () => {
  it("starts with a useful list even when the desktop remembers the floor, and reveals navigation on demand", async () => {
    window.localStorage.setItem(VIEW_STORAGE_KEY, JSON.stringify({ rail: "sky", camera: "sky", shot: SHOTS.sky }));
    show();
    expect(screen.getByRole("button", { name: "Agent List" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByRole("region", { name: "Interactive agency floor" })).not.toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /Status pending/ })).toHaveLength(10);
    expect(screen.queryByRole("navigation", { name: "Sanctum" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Menu" }));
    expect(screen.getByRole("button", { name: "Close menu" })).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("link", { name: "Market" })).toBeInTheDocument();
    fireEvent.keyDown(screen.getByRole("link", { name: "Market" }), { key: "Escape" });
    expect(screen.queryByRole("navigation", { name: "Sanctum" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Menu" })).toHaveFocus();
    fireEvent.click(screen.getByRole("button", { name: "Sky View" }));
    expect(screen.getByRole("region", { name: "Interactive agency floor" })).toHaveAttribute("tabindex", "0");
    expect(JSON.parse(window.localStorage.getItem(COMPACT_VIEW_STORAGE_KEY) ?? "{}").rail).toBe("sky");
    expect(JSON.parse(window.localStorage.getItem(VIEW_STORAGE_KEY) ?? "{}").rail).toBe("sky");
    await screen.findByText("Paper trading");
  });

  it("separates actual platform, provider, trading, and fresh worker status", async () => {
    show();
    expect(screen.queryByRole("complementary", { name: "Workspace status" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Workspace status" }));
    const status = screen.getByRole("complementary", { name: "Workspace status" });
    expect(await within(status).findByText("Platform online")).toBeInTheDocument();
    const connections = within(status).getByRole("region", { name: "Connections and trading" });
    expect(within(connections).getByText("paper")).toBeInTheDocument();
    expect(within(connections).getAllByText("connected")).toHaveLength(2);
    expect(within(connections).getByText("AI generated")).toBeInTheDocument();
    expect(within(connections).getByText("disabled")).toBeInTheDocument();
    expect(within(status).getByText("Scheduled desks").parentElement).toHaveTextContent("10");
    expect(within(status).getByText("Jobs running").parentElement).toHaveTextContent("1");
    expect(within(status).getByText("Recent work events").parentElement).toHaveTextContent("1");
    expect(within(connections).getByText(/Orders are simulated/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Hide status" }));
    expect(screen.queryByRole("complementary", { name: "Workspace status" })).not.toBeInTheDocument();
  });

  it("does not turn an unavailable provider check into a disconnected platform", async () => {
    providersAvailable = false;
    show();
    fireEvent.click(screen.getByRole("button", { name: "Workspace status" }));
    const status = screen.getByRole("complementary", { name: "Workspace status" });
    await within(status).findByText("Platform online");
    const connections = within(status).getByRole("region", { name: "Connections and trading" });
    await waitFor(() => expect(within(connections).getAllByText("unavailable")).toHaveLength(3));
    expect(within(connections).queryByText("disconnected")).not.toBeInTheDocument();
  });

  it("opens modal chat from a desk and returns keyboard focus to it when Escape closes chat", async () => {
    show();
    const opener = screen.getByRole("button", { name: /Aegis\s*RISK-01/ });
    opener.focus();
    fireEvent.click(opener);
    const dialog = await screen.findByRole("dialog", { name: "Chat with Aegis" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    const composer = within(dialog).getByRole("textbox", { name: "Message Aegis" });
    await waitFor(() => expect(composer).toHaveFocus());
    fireEvent.keyDown(composer, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(opener).toHaveFocus();
  });
});
