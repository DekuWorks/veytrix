import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { ReactElement } from "react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiGet } from "../api/client";
import * as content from "../content";
import { AuditPage } from "./AuditPage";
import { EventsPage } from "./EventsPage";
import { LiveGatePage } from "./LiveGatePage";
import { OverviewPage } from "./OverviewPage";
import { PortfolioPage } from "./PortfolioPage";
import { ReconciliationPage } from "./ReconciliationPage";
import { ResearchPage } from "./ResearchPage";
import { RiskPage } from "./RiskPage";
import { SanctumPage } from "./SanctumPage";
import { SettingsPage } from "./SettingsPage";
import { StrategyPage } from "./StrategyPage";
import { SupervisorPage } from "./SupervisorPage";
import { SystemPage } from "./SystemPage";
import { TreasuryPage } from "./TreasuryPage";
import { WorldviewPage } from "./WorldviewPage";
import { AppShell } from "../shell/AppShell";

vi.mock("../api/base", () => ({
  API_BASE: "",
  HOSTED_BUILD: true,
  SIGNED_OUT_EVENT: "veytrix:signed-out",
  noteStatus: () => undefined,
}));

vi.mock("../api/client", async (original) => ({
  ...(await original<typeof import("../api/client")>()),
  apiGet: vi.fn(),
}));

const HOSTED = {
  service: "veytrix-api",
  status: "ok",
  env: "hosted",
  trading_mode: "paper",
  live_broker: "disabled",
  auth: "owner_session",
  sample_data: true,
  execution_permitted: false,
  order_submitted: false,
  order_route: "absent",
  agents_registered: 10,
  agents_can_trade: false,
  database: "up",
  daily_weekly_stops_enforced: false,
  rate_limit: "process_local",
  csrf: "origin_check",
  versions: { api: "0.1.0", python: "3.12.0" },
};
const LOCAL = { ...HOSTED, env: "local", auth: "not_configured", csrf: "not_implemented" };

function answer(diagnostics: unknown, runtimeMode: string) {
  vi.mocked(apiGet).mockImplementation((path: string) => {
    if (path.endsWith("/health") && !path.includes("market")) {
      return Promise.resolve({ status: "ok" });
    }
    if (path.endsWith("/ready")) {
      return Promise.resolve({ status: "ready", database: "up" });
    }
    if (path.endsWith("/diagnostics") || path.endsWith("/system/status")) {
      return Promise.resolve(diagnostics);
    }
    if (path.endsWith("/providers/posture")) {
      return Promise.resolve({ runtime_mode: runtimeMode });
    }
    return Promise.reject(new Error("offline"));
  });
}

function show(page: ReactElement) {
  return render(<MemoryRouter>{page}</MemoryRouter>);
}

const FALSE_WHEN_HOSTED =
  /this machine|loopback|local-only|not authenticated|authentication is not configured|local (audit|size|database|process|posture|api|config|diagnostics|research)|from this branch|mode: development/i;

beforeEach(() => {
  window.localStorage.clear();
  answer(HOSTED, "paper");
});

describe("hosted wording", () => {
  it.each([
    ["Audit", <AuditPage />],
    ["Events", <EventsPage />],
    ["Live gate", <LiveGatePage />],
    ["Overview", <OverviewPage />],
    ["Portfolio", <PortfolioPage />],
    ["Reconciliation", <ReconciliationPage />],
    ["Research", <ResearchPage />],
    ["Risk", <RiskPage />],
    ["Sanctum", <SanctumPage />],
    ["Settings", <SettingsPage />],
    ["Strategy", <StrategyPage />],
    ["Supervisor", <SupervisorPage />],
    ["System", <SystemPage />],
    ["Treasury", <TreasuryPage />],
    ["Worldview", <WorldviewPage />],
    ["Shell", <AppShell>Page</AppShell>],
  ])("%s does not claim to be local", async (_name, page) => {
    const { container } = show(page);
    await vi.waitFor(() => expect(container.textContent).not.toMatch(/Checking|Loading (system|settings)/));
    expect(container.textContent).not.toMatch(FALSE_WHEN_HOSTED);
  });

  it("uses hosted text for every shared notice", () => {
    const { AUTH_NOTICE, ...shown } = content;
    expect(AUTH_NOTICE).toContain("Authentication is not configured");
    for (const text of Object.values(shown)) {
      expect(text).not.toMatch(FALSE_WHEN_HOSTED);
    }
  });

  it("types the machine's location only where the running mode is checked", () => {
    const sources = import.meta.glob<string>("../**/*.{ts,tsx}", {
      query: "?raw",
      import: "default",
      eager: true,
    });
    const found = Object.entries(sources)
      .filter(([path]) => !path.includes(".test."))
      .filter(([, text]) => /this machine|loopback/i.test(text.replace(/\s+/g, " ")))
      .map(([path]) => path.replace(/^(\.\.|\.)\//, ""))
      .sort();
    expect(found).toEqual(["OverviewPage.tsx", "content.ts"]);
  });

  it.each([
    ["Activity", "Veytrix audit"],
    ["Logs", /^Veytrix size rows only\./],
  ])("labels stored rows as Veytrix's own under %s", (rail, text) => {
    show(<SanctumPage />);
    fireEvent.click(screen.getByRole("button", { name: rail }));
    expect(screen.getByText(text)).toBeInTheDocument();
  });

  it("keeps the no-order wording on the hosted pages", () => {
    show(<ResearchPage />);
    expect(
      screen.getByText("Research notes stored on the private Veytrix server. No order is sent."),
    ).toBeInTheDocument();
  });
});

describe("overview build posture", () => {
  it("describes the hosted paper build from the API", async () => {
    show(<OverviewPage />);
    expect(await screen.findByText("Login on")).toBeInTheDocument();
    expect(screen.getByText(/^Hosted paper build\. The cards below/)).toBeInTheDocument();
    expect(screen.queryByText("Not configured")).not.toBeInTheDocument();
  });

  it("keeps the local wording when the API says local", async () => {
    answer(LOCAL, "development");
    show(<OverviewPage />);
    expect(await screen.findByText("Not configured")).toBeInTheDocument();
    expect(screen.getByText("Loopback binding is not a login.")).toBeInTheDocument();
    expect(screen.getByText(/^Local posture for this build\. The cards below/)).toBeInTheDocument();
  });

  it.each([
    ["the API cannot be reached", null],
    ["the API reports a mix that cannot be real", { ...HOSTED, auth: "not_configured" }],
  ])("claims neither when %s", async (_name, diagnostics) => {
    if (diagnostics === null) {
      vi.mocked(apiGet).mockRejectedValue(new Error("offline"));
    } else {
      answer(diagnostics, "paper");
    }
    show(<OverviewPage />);
    expect(await screen.findByText("Unknown")).toBeInTheDocument();
    expect(screen.getByText(/^The state of this build is unknown\./)).toBeInTheDocument();
    expect(screen.queryByText("Login on")).not.toBeInTheDocument();
    expect(screen.queryByText("Loopback binding is not a login.")).not.toBeInTheDocument();
  });
});

describe("sanctum mode", () => {
  it("shows the mode the API runs in, and unknown without an answer", async () => {
    show(<SanctumPage />);
    expect(screen.getByText("Mode: unknown")).toBeInTheDocument();
    expect(await screen.findByText("Mode: paper")).toBeInTheDocument();
    cleanup();

    answer(LOCAL, "development");
    show(<SanctumPage />);
    expect(await screen.findByText("Mode: development")).toBeInTheDocument();
    cleanup();

    answer(HOSTED, "live");
    show(<SanctumPage />);
    await vi.waitFor(() => expect(apiGet).toHaveBeenCalledWith("/api/v1/providers/posture"));
    expect(screen.getByText("Mode: unknown")).toBeInTheDocument();
  });
});
