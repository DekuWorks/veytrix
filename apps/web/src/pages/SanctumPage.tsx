import { useEffect, useRef, useState } from "react";
import { Link, NavLink } from "react-router-dom";
import { apiGet, apiPost } from "../api/client";
import { SignOutButton } from "../auth/SignOutButton";
import {
  type AgentCode,
  type AgentDesk,
  type AgentListResponse,
  type AuditLogListResponse,
  type SystemStatusResponse,
} from "../api/types";
import { OWN_RECORDS } from "../content";
import { isRegistry } from "../sanctum/activity";
import { type ActivityLine } from "../sanctum/ui/ActivityFeed";
import { ChatPanel } from "../sanctum/ui/ChatPanel";
import { ConversationMonitor } from "../sanctum/ui/ConversationMonitor";
import { useComms } from "../comms/useComms";
import { PaperDeskCards, PaperOperationsHeader, PaperWorkEvents, deskState, sourceName } from "../paper/PaperOperations";
import { dateLabel, readable, snapshotCurrent, workerCurrent } from "../paper/operations";
import { usePaperOperations } from "../paper/usePaperOperations";
import { Icon } from "../sanctum/ui/Icon";
import { LogPanel, type SanctumLog } from "../sanctum/ui/LogPanel";
import { SkyFloor } from "../sanctum/ui/SkyFloor";
import { nextBoardroom } from "../sanctum/wednesday";
import { isCompactLayout, useCompactLayout } from "../sanctum/useCompactLayout";
import {
  type CameraName,
  type RailId,
  COMPACT_VIEW_STORAGE_KEY,
  VIEW_STORAGE_KEY,
  SHOTS,
  SKY_VIEW,
  type Shot,
  loadView,
  returnToSky,
  saveView,
} from "../sanctum/viewPreference";
import "../sanctum/ui/sanctum.css";

const NAV = [
  { to: "/sanctum", label: "Sanctum", icon: "home" },
  { to: "/market", label: "Market", icon: "chart" },
  { to: "/portfolio", label: "Portfolio", icon: "case" },
  { to: "/agency", label: "Agents", icon: "users" },
  { to: "/strategy", label: "Strategy", icon: "shield" },
  { to: "/research", label: "Research", icon: "book" },
  { to: "/treasury", label: "Treasury", icon: "vault" },
  { to: "/worldview", label: "Worldview", icon: "globe" },
  { to: "/settings", label: "Settings", icon: "gear" },
] as const;

const RAIL = [
  { id: "sky", label: "Sky View", icon: "home" },
  { id: "floor", label: "Floor View", icon: "grid" },
  { id: "agents", label: "Agent List", icon: "users" },
  { id: "activity", label: "Activity", icon: "pulse" },
  { id: "boardroom", label: "Boardroom", icon: "podium" },
  { id: "cameras", label: "Cameras", icon: "camera" },
  { id: "talk", label: "Conversations", icon: "book" },
  { id: "logs", label: "Logs", icon: "list" },
] as const;

const ROSTER: Record<string, { name: string; role: string }> = {
  "SUPERVISOR-01": { name: "Roads", role: "AI Commander" },
  "DAY-01": { name: "Dayvid", role: "Day desk" },
  "STOCK-01": { name: "Vex", role: "Stock desk" },
  "CRYPTO-01": { name: "Nyx", role: "Crypto desk" },
  "DEFI-01": { name: "Cipher", role: "DeFi desk" },
  "ETF-01": { name: "Lyra", role: "ETF desk" },
  "RESEARCH-01": { name: "Astra", role: "Research desk" },
  "RISK-01": { name: "Aegis", role: "Risk desk" },
  "TREASURY-01": { name: "Midas", role: "Treasury desk" },
  "FUTURES-01": { name: "Futures", role: "Futures desk" },
};

const PERSONAS: Record<string, string> = Object.fromEntries(
  Object.entries(ROSTER).filter(([code]) => code !== "FUTURES-01").map(([code, row]) => [code, row.name]),
);

function deskIdentity(code: string): { name: string; role: string } {
  return ROSTER[code] ?? { name: code, role: "Desk" };
}

const ZONES = [
  { label: "Trading desks (4)", color: "#3dff9a" },
  { label: "Research / analysis (2)", color: "#c084fc" },
  { label: "Risk / treasury (2)", color: "#f5c542" },
  { label: "Command center (1)", color: "#22d3ee" },
  { label: "Boardroom (1)", color: "#34d399" },
  { label: "Lounge & workspaces (shared)", color: "#c4a574" },
];

function formatClock(date: Date): string {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York",
    weekday: "short",
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
    hour12: true,
    timeZoneName: "short",
  }).formatToParts(date);
  const get = (type: Intl.DateTimeFormatPartTypes) => parts.find((part) => part.type === type)?.value ?? "";
  return `${get("weekday")}, ${get("month")} ${get("day")}, ${get("year")} ${get("hour")}:${get("minute")} ${get("dayPeriod")} ${get("timeZoneName")}`;
}

function FeedList({ lines }: { lines: ActivityLine[] }) {
  return (
    <ul className="sx-feed">
      {lines.map((line) => (
        <li key={line.id}>
          <i className="led" />
          <span>{line.message}</span>
          <time>{line.time}</time>
        </li>
      ))}
    </ul>
  );
}

const SIDEBAR_KEY = "veytrix.sanctum.sidebar";

function readSidebarCollapsed(): boolean {
  try {
    return window.localStorage.getItem(SIDEBAR_KEY) === "collapsed";
  } catch {
    return false;
  }
}

function readInitialView() {
  try {
    return loadView(window.localStorage, isCompactLayout() ? COMPACT_VIEW_STORAGE_KEY : VIEW_STORAGE_KEY);
  } catch {
    return isCompactLayout() ? { ...SKY_VIEW, rail: "agents" as const } : SKY_VIEW;
  }
}

export function SanctumPage() {
  const compact = useCompactLayout();
  const [view] = useState(readInitialView);
  const [rail, setRail] = useState<RailId>(view.rail);
  const [navCollapsed, setNavCollapsed] = useState(readSidebarCollapsed);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const menuTrigger = useRef<HTMLButtonElement>(null);
  const [statusOpen, setStatusOpen] = useState(false);
  const [shot, setShot] = useState<Shot>(view.shot);
  const [camera, setCamera] = useState<CameraName>(view.camera);
  const [selected, setSelected] = useState<AgentCode>("SUPERVISOR-01");
  const [deskOpen, setDeskOpen] = useState(false);
  const [registryDown, setRegistryDown] = useState(false);
  const [agents, setAgents] = useState<AgentDesk[] | null>(null);
  const [personas, setPersonas] = useState(PERSONAS);
  const [logs, setLogs] = useState<SanctumLog[]>([]);
  const [health, setHealth] = useState<string>("checking");
  const [claude, setClaude] = useState("checking");
  const [alpaca, setAlpaca] = useState("checking");
  const [liveBroker, setLiveBroker] = useState("checking");
  const [mode, setMode] = useState("unknown");
  const [speechOrigin, setSpeechOrigin] = useState("checking");
  const [clock, setClock] = useState("");
  const [boardroom, setBoardroom] = useState(() => nextBoardroom(new Date()));
  const [following, setFollowing] = useState(false);
  const [monitorFollow, setMonitorFollow] = useState<string | null>(null);
  const [activity, setActivity] = useState<Record<string, string>>({});
  const [onlineAgents, setOnlineAgents] = useState<number | null>(null);
  const [taskNotes, setTaskNotes] = useState<{ id: string; text: string }[]>([]);
  const [acked, setAcked] = useState<string[]>([]);
  const comms = useComms();
  const operations = usePaperOperations();

  useEffect(() => {
    try {
      window.localStorage.setItem(SIDEBAR_KEY, navCollapsed ? "collapsed" : "expanded");
    } catch {
      // Storage can be blocked. The choice still applies for this visit.
    }
  }, [navCollapsed]);

  useEffect(() => {
    try {
      saveView(window.localStorage, { rail, camera, shot }, compact ? COMPACT_VIEW_STORAGE_KEY : VIEW_STORAGE_KEY);
    } catch {
      // Storage can be blocked. The choice still applies for this visit.
    }
  }, [rail, camera, shot, compact]);

  useEffect(() => {
    let stop = false;
    const tick = () => {
      void apiGet<{ agents: { agent_code: string; lifecycle: string; heartbeat_fresh: boolean }[] }>(
        "/api/v1/comms/presence",
      )
        .then((body) => {
          if (stop) {
            return;
          }
          const next: Record<string, string> = {};
          for (const agent of body.agents) {
            next[agent.agent_code] = agent.heartbeat_fresh ? agent.lifecycle : "offline";
          }
          setActivity(next);
          setOnlineAgents(body.agents.filter((agent) => agent.heartbeat_fresh).length);
        })
        .catch(() => {
          if (!stop) {
            setOnlineAgents(null);
            setActivity({});
          }
        });
      void apiGet<{ tasks: { id: string; assignee_code: string; subject: string; status: string }[] }>(
        "/api/v1/comms/tasks",
      )
        .then((body) => {
          if (stop) {
            return;
          }
          setTaskNotes(
            body.tasks
              .filter((task) => task.status === "blocked" || task.status === "failed" || task.status === "completed")
              .slice(0, 4)
              .map((task) => ({
                id: task.id,
                text: `${task.assignee_code} · ${task.subject} is ${task.status}.`,
              })),
          );
        })
        .catch(() => undefined);
    };
    tick();
    const id = window.setInterval(tick, 4000);
    return () => {
      stop = true;
      window.clearInterval(id);
    };
  }, []);

  useEffect(() => {
    document.title = "Sanctum · Veytrix";
    const tick = () => {
      const now = new Date();
      setClock(formatClock(now));
      setBoardroom(nextBoardroom(now));
    };
    tick();
    const clockId = window.setInterval(tick, 30_000);
    let cancelled = false;
    void apiGet<AgentListResponse>("/api/v1/agents")
      .then((body) => {
        if (cancelled) {
          return;
        }
        if (!isRegistry(body)) {
          setRegistryDown(true);
          return;
        }
        setAgents(body.agents);
      })
      .catch(() => {
        if (!cancelled) {
          setRegistryDown(true);
        }
      });
    void apiGet<{ personas?: Record<string, string> }>("/api/v1/inference/posture")
      .then((body) => {
        if (!cancelled && body.personas) {
          setPersonas((current) => ({ ...current, ...body.personas }));
        }
      })
      .catch(() => undefined);
    void apiGet<AuditLogListResponse>("/api/v1/audit/log")
      .then((body) => {
        if (cancelled) {
          return;
        }
        setLogs(
          body.events.map((event) => ({
            id: event.id,
            time: event.created_at,
            level: "info" as const,
            service: event.symbol,
            message: `${event.action} ${event.shares} shares. No order is sent.`,
          })),
        );
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
      window.clearInterval(clockId);
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    let generation = 0;
    let activeController: AbortController | null = null;
    let deadline: number | undefined;
    const unavailableProviders = () => {
      setClaude("unavailable");
      setSpeechOrigin("unavailable");
      setAlpaca("unavailable");
    };
    const unavailablePlatform = () => {
      setHealth("unread");
      setMode("unknown");
      setLiveBroker("unavailable");
    };
    const refresh = () => {
      const requestGeneration = ++generation;
      activeController?.abort();
      window.clearTimeout(deadline);
      const controller = new AbortController();
      activeController = controller;
      let providersPending = true;
      let platformPending = true;
      const current = () => !cancelled && requestGeneration === generation;
      const acceptsResult = () => current() && !controller.signal.aborted;
      deadline = window.setTimeout(() => {
        if (!current()) return;
        controller.abort();
        // Mark stale values even if a stalled transport does not reject on abort.
        if (providersPending) unavailableProviders();
        if (platformPending) unavailablePlatform();
      }, 10_000);

      const providers = apiGet<{
        claude?: string;
        connected?: boolean;
        speech_origin?: string;
        alpaca_paper?: string;
        error_class?: string | null;
      }>("/api/v1/inference/language", { signal: controller.signal })
        .then((body) => {
          if (!acceptsResult()) return;
          setAlpaca(body.alpaca_paper === "connected" ? "connected" : body.alpaca_paper === "disconnected" ? "disconnected" : "unavailable");
          const connected = body.connected === true && body.claude === "connected";
          setClaude(connected ? "connected" : body.claude === "disconnected" && body.connected === false
            ? body.error_class === "verification_expired" ? "Not recently checked" : "disconnected" : "unavailable");
          setSpeechOrigin(body.speech_origin === "model_generated" && connected ? "model_generated"
            : body.speech_origin === "scripted" ? "scripted" : body.speech_origin === "tool_verified" ? "tool_verified"
            : body.speech_origin === "simulated" ? "simulated" : "unavailable");
        })
        .catch(() => { if (acceptsResult()) unavailableProviders(); })
        .finally(() => { providersPending = false; });
      const platform = apiGet<SystemStatusResponse>("/api/v1/system/status", { signal: controller.signal })
        .then((body) => {
          if (!acceptsResult()) return;
          setHealth(body.database === "up" ? "Database up" : "Database down");
          setMode(body.trading_mode === "paper" ? "paper" : "unknown");
          setLiveBroker(body.live_broker === "disabled" ? "disabled" : "unknown");
        })
        .catch(() => { if (acceptsResult()) unavailablePlatform(); })
        .finally(() => { platformPending = false; });
      void Promise.allSettled([providers, platform]).then(() => {
        if (current()) window.clearTimeout(deadline);
      });
    };
    const onVisible = () => { if (document.visibilityState === "visible") refresh(); };
    refresh();
    const interval = window.setInterval(refresh, 30_000);
    window.addEventListener("focus", refresh);
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      cancelled = true;
      activeController?.abort();
      window.clearTimeout(deadline);
      window.clearInterval(interval);
      window.removeEventListener("focus", refresh);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, []);

  const applyCamera = (name: keyof typeof SHOTS, nextRail?: RailId) => {
    setShot(SHOTS[name]);
    setCamera(name);
    if (nextRail) {
      setRail(nextRail);
      setDeskOpen(false);
    }
  };

  const nudge = (dx: number, dy: number) => {
    setCamera("custom");
    setShot((current) => ({
      ...current,
      x: Math.max(-180, Math.min(180, current.x + dx)),
      y: Math.max(-180, Math.min(180, current.y + dy)),
    }));
  };

  const zoom = (delta: number) => {
    setCamera("custom");
    setShot((current) => ({ ...current, scale: Math.max(0.85, Math.min(1.8, current.scale + delta)) }));
  };

  const selectedAgent = agents?.find((agent) => agent.code === selected);
  const registered = agents?.length ?? 0;
  const rosterRows = (Object.keys(ROSTER) as AgentCode[]).map((code) => {
    const agent = agents?.find((item) => item.code === code);
    const who = deskIdentity(code);
    return {
      code,
      name: who.name,
      role: who.role,
      status: agent?.status ?? "unread",
      display: agent?.display_name ?? "Registry row",
      operation: operations.data?.desks.find((desk) => desk.agent_code === code),
    };
  });
  const auditLines: ActivityLine[] = logs.map((log) => ({
    id: log.id,
    message: log.message,
    time: log.time,
  }));
  const operationsConnected = workerCurrent(operations.data, operations.status, operations.now);
  const internalSimulationLabel = !operations.data ? operations.status === "loading" ? "Checking" : "Unavailable"
    : !snapshotCurrent(operations.data, operations.status, operations.now) ? "Status unconfirmed"
    : !operations.data.enabled ? "Not enabled"
    : operations.data.account?.paused ? "Entries paused"
    : operations.data.account?.risk?.halted ? "New entries on hold"
    : operationsConnected ? "Worker connected" : "Worker pending";
  const runtimeActivity = operations.data
    ? Object.fromEntries(operations.data.desks.map((desk) => [desk.agent_code, operationsConnected ? desk.state === "running" ? "working" : desk.state : "offline"]))
    : activity;
  const deskLine = operations.data
    ? `${operations.data.desks.length} desk jobs recorded. ${operationsConnected ? "Worker connected." : "Worker status is not current."} See Agent List for results and blockers.`
    : "Operational desk status is unavailable.";
  const showFloor =
    rail === "sky" || rail === "floor" || rail === "cameras" || rail === "boardroom" || (!compact && rail === "talk");
  const healthy = health === "Database up";
  const platformLabel = healthy ? "Platform online" : health === "checking" ? "Checking status" : health === "Database down" ? "Service issue" : "Status unavailable";
  const agencyLabel = registryDown ? "Registry unavailable" : agents ? "Registry connected" : "Checking registry";
  const workspaceViews = compact ? [RAIL[2], RAIL[0], RAIL[3], RAIL[6], RAIL[4], RAIL[1], RAIL[5], RAIL[7]] : RAIL;

  // A plain function, not a component: a component declared here would remount the chat on every render.
  function deskDetail(floating: boolean) {
    const who = deskIdentity(selected);
    return (
      <ChatPanel
        key={selected}
        code={selected}
        name={who.name}
        role={who.role}
        status={`${selectedAgent?.display_name ?? "Registry row"}. Status ${selectedAgent?.status ?? "unread"}`}
        modelFlags={comms.flags}
        floating={floating}
        following={following}
        onFollow={setFollowing}
        onResult={comms.ingest}
        onClose={() => setDeskOpen(false)}
      />
    );
  }

  return (
    <div className={`sanctum${navCollapsed ? " is-nav-collapsed" : ""}${compact ? " is-compact" : ""}`}>
      <a className="skip-link" href="#sanctum-content">
        Skip to workspace
      </a>
      <header className="sx-top">
        <div className="sx-brand-capsule">
          <Link to="/" className="sx-brand">
            <span className="sx-mark" aria-hidden="true">
              V
            </span>
            VEYTRIX
          </Link>
          {!compact ? <button
            type="button"
            className="sx-collapse"
            aria-expanded={!navCollapsed}
            aria-controls="sanctum-views"
            aria-label={navCollapsed ? "Expand sidebar" : "Minimise sidebar"}
            onClick={() => setNavCollapsed((value) => !value)}
          >
            <svg
              width="16"
              height="16"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.7"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <path d={navCollapsed ? "m9 6 6 6-6 6" : "m15 6-6 6 6 6"} />
            </svg>
          </button> : null}
        </div>
        {compact ? (
          <button
            ref={menuTrigger}
            type="button"
            className="sx-nav-toggle"
            aria-expanded={mobileNavOpen}
            aria-controls="sanctum-navigation"
            onClick={() => setMobileNavOpen((open) => !open)}
          >
            <Icon name="grid" />
            {mobileNavOpen ? "Close menu" : "Menu"}
          </button>
        ) : null}
        <nav id="sanctum-navigation" aria-label="Sanctum" className="sx-nav" hidden={compact && !mobileNavOpen} onKeyDown={(event) => {
          if (compact && event.key === "Escape") {
            setMobileNavOpen(false);
            menuTrigger.current?.focus();
          }
        }}>
          {NAV.map((item) => (
            <NavLink key={item.to} to={item.to} onClick={() => setMobileNavOpen(false)}>
              <Icon name={item.icon} />
              {item.label}
            </NavLink>
          ))}
          <SignOutButton />
        </nav>
        <div className="sx-meta">
          <span className={`sx-pill${healthy ? "" : " is-pending"}`}>
            <i className={`led${healthy ? "" : " tone-amber"}`} aria-hidden="true" />
            {healthy ? "Online" : health === "checking" ? "Checking status" : "Status unavailable"}
          </span>
          <span className="sx-view-label">
            <Icon name="camera" />
            {RAIL.find((item) => item.id === rail)?.label ?? "Sky View"}
          </span>
          <span className="sx-clock">{clock}</span>
        </div>
      </header>

      <section className="sx-workspace-heading" aria-label="Workspace overview">
        <div>
          <p className="sx-eyebrow">Your research workspace</p>
          <h1>Sanctum <span>{RAIL.find((item) => item.id === rail)?.label}</span></h1>
        </div>
        <div className="sx-workspace-actions">
          <span className="sx-paper-label">{mode === "paper" ? "Paper trading" : "Trading status pending"}</span>
          {compact ? (
            <button type="button" className="vx-btn" aria-controls="sanctum-status" aria-expanded={statusOpen} onClick={() => setStatusOpen((open) => !open)}>
              {statusOpen ? "Hide status" : "Workspace status"}
            </button>
          ) : null}
        </div>
      </section>

      <div className={!compact && navCollapsed ? "sx-body is-nav-collapsed" : "sx-body"}>
        <nav id="sanctum-views" aria-label="Sanctum views" className="sx-rail" hidden={!compact && navCollapsed}>
          <div className="sx-kicker">
            <Icon name="home" />
            Sanctum
          </div>
          {workspaceViews.map((item) => (
            <button
              key={item.id}
              type="button"
              aria-pressed={rail === item.id}
              onClick={() => {
                setDeskOpen(false);
                if (item.id === "sky") {
                  applyCamera("sky", "sky");
                } else if (item.id === "floor") {
                  applyCamera("floor", "floor");
                } else if (item.id === "boardroom") {
                  applyCamera("meeting", "boardroom");
                } else if (item.id === "cameras") {
                  applyCamera("center", "cameras");
                } else {
                  setRail(item.id);
                }
              }}
            >
              <Icon name={item.icon} />
              {item.label}
            </button>
          ))}
        </nav>

        <main id="sanctum-content" tabIndex={-1} className={`sx-main${showFloor ? " has-floor" : ""}`}>
          {showFloor && compact ? <p className="sx-floor-hint">Swipe to explore the floor. Choose Agent List for all desk details.</p> : null}
          {showFloor ? (
            <SkyFloor
              shot={shot}
              persona={(code) => personas[code] ?? deskIdentity(code).name}
              selected={deskOpen ? selected : null}
              onDesk={(code) => {
                setSelected(code);
                setDeskOpen(true);
              }}
              onBoardroom={() => applyCamera("meeting", "boardroom")}
              speech={comms.frame.speech}
              gather={comms.frame.gather}
              follow={(following && deskOpen ? selected : (monitorFollow as AgentCode | null)) || null}
              onAvatar={(code) => {
                comms.speakLast(code);
              }}
              activity={runtimeActivity}
              compact={compact}
            />
          ) : null}
          {showFloor && taskNotes.some((note) => !acked.includes(note.id)) ? (
            <div className="sx-task-alert" role="status">
              {taskNotes
                .filter((note) => !acked.includes(note.id))
                .slice(0, 2)
                .map((note) => (
                  <span key={note.id}>
                    {note.text}{" "}
                    <button
                      type="button"
                      className="vx-btn"
                      onClick={() => {
                        void apiPost<{ status: string }>(`/api/v1/desks/alerts/${note.id}/ack`, {}).then(() => {
                          setAcked((current) => [...current, note.id]);
                        });
                      }}
                    >
                      Acknowledge
                    </button>
                  </span>
                ))}
            </div>
          ) : null}
          {showFloor && comms.notice ? <p className="cx-floor-note">{comms.notice}</p> : null}
          {showFloor && rail === "floor" ? (
            <p className="floor-caption">
              Floor view. The desks stay clickable. {deskLine}
            </p>
          ) : null}
          {showFloor && rail === "cameras" ? (
            <p className="floor-caption">Use the camera controls in Workspace status to pan and zoom.</p>
          ) : null}
          {showFloor && rail === "boardroom" ? (
            <aside className="floor-note">
              <h2>Wednesday boardroom</h2>
              <p>{boardroom}</p>
              <p>
                Open Conversations to start a research session. This schedule does not create a calendar event.
              </p>
              <ul>
                {rosterRows.map((row) => (
                  <li key={row.code}>
                    {row.name} · {row.code} · {row.role}
                  </li>
                ))}
              </ul>
            </aside>
          ) : null}
          {showFloor && deskOpen ? deskDetail(true) : null}

          {rail === "agents" ? (
            <div id="sanctum-floor" className="alt-view alt-grid">
              <div>
                <div className="po-roster-summary"><PaperOperationsHeader model={operations} controls /></div>
                <h2>Agent list</h2>
                <p className="sx-note">Review the latest job result, open its schedule, or choose a desk to start a conversation.</p>
                <ul className="roster">
                  {rosterRows.map((row) => (
                    <li key={row.code}>
                      <button
                        type="button"
                        className="roster-btn"
                        aria-pressed={deskOpen && selected === row.code}
                        aria-haspopup="dialog"
                        onClick={() => {
                          setSelected(row.code);
                          setDeskOpen(true);
                        }}
                      >
                        <strong>{row.name}</strong>
                        <span className="roster-code">{row.code}</span>
                        <span className="roster-role">{row.role}</span>
                        <span className="roster-status"><i className={`led${operationsConnected && row.operation?.state === "running" ? "" : " tone-amber"}`} aria-hidden="true" />{operations.data ? deskState(row.operation, operations) : operations.status === "loading" ? "Status pending" : "Job status unavailable"}</span>
                        {row.operation ? <>
                          <span className="po-inline-job">{readable(row.operation.job_kind)} · {row.operation.latest_summary ?? "Awaiting first result."}</span>
                          {row.operation.block_reason ? <span className="po-inline-job">Blocked: {readable(row.operation.block_reason)}</span> : null}
                          <span className="po-inline-source">{sourceName(row.operation.source_id)} · Data {dateLabel(row.operation.data_at)}</span>
                        </> : null}
                      </button>
                      <Link className="po-link" to={`/agency/${row.code}`}>Results &amp; schedule for {row.name}</Link>
                    </li>
                  ))}
                </ul>
              </div>
              {deskOpen ? deskDetail(compact) : <div className="sx-desk-empty"><Icon name="users" /><h2>Your team, one conversation away</h2><p>Open any desk to see its transcript and ask a question. Research and simulated trading stay clearly labelled.</p></div>}
            </div>
          ) : null}

          {rail === "activity" ? (
            <div id="sanctum-floor" className="alt-view po-stack">
              <h2>Agency activity</h2>
              <PaperOperationsHeader model={operations} controls />
              <PaperWorkEvents model={operations} />
              <details className="po-policy"><summary>All desk jobs and blockers</summary><PaperDeskCards model={operations} /></details>
              <h2 className="view-gap">{OWN_RECORDS} audit</h2>
              {auditLines.length === 0 ? (
                <p className="sx-note">No audit records yet.</p>
              ) : (
                <FeedList lines={auditLines} />
              )}
            </div>
          ) : null}

          {rail === "talk" ? (
            <aside className="cx-drawer" aria-label="Conversations">
              <button type="button" className="vx-btn cx-drawer-close" onClick={() => { setMonitorFollow(null); setRail("agents"); }}>Back to agent list</button>
              <ConversationMonitor comms={comms} onFollowAgent={setMonitorFollow} />
            </aside>
          ) : null}

          {rail === "logs" ? (
            <div id="sanctum-floor" className="alt-view">
              <h2>Audit log</h2>
              <p className="sx-note">Sizing calculations from your research records.</p>
              {logs.length === 0 ? (
                <p className="sx-note">No audit rows yet.</p>
              ) : (
                <LogPanel logs={logs} />
              )}
            </div>
          ) : null}
        </main>

        <aside id="sanctum-status" aria-label="Workspace status" className="sx-side" hidden={compact && !statusOpen}>
          <div className="sx-title">
            <Icon name="bars" />
            <div>
              <h2>Workspace status</h2>
              <p>{platformLabel}</p>
            </div>
          </div>
          <section className="sx-block">
            <h2>Agency Status</h2>
            <p className={registryDown ? "sx-op warn" : "sx-op"}>
              <i className={`led ${registryDown ? "tone-red" : ""}`} />
              {agencyLabel}
            </p>
            <dl className="sx-stats">
              <div>
                <dt><i className="led" aria-hidden="true" /> Scheduled desks</dt>
                <dd>
                  {operations.data ? operations.data.desks.filter((desk) => desk.interval_seconds > 0).length : "Unknown"}
                </dd>
              </div>
              <div>
                <dt><i className={`led${operationsConnected ? "" : " tone-amber"}`} aria-hidden="true" /> Jobs running</dt>
                <dd>{operationsConnected ? operations.data?.desks.filter((desk) => desk.state === "running").length : "Unconfirmed"}</dd>
              </div>
              <div>
                <dt><i className="led tone-amber" aria-hidden="true" /> Registered desks</dt>
                <dd>{agents ? registered : registryDown ? "Unavailable" : "Checking"}</dd>
              </div>
              <div>
                <dt><i className="led tone-amber" aria-hidden="true" /> Recent work events</dt>
                <dd>{operations.data ? operations.data.events.length : "Unknown"}</dd>
              </div>
            </dl>
            <p className="sx-note">Scheduled desks can be idle between runs. Event counts cover the recent records returned by the worker.</p>
          </section>
          <section className="sx-block" aria-label="Connections and trading">
            <h2>Connections &amp; trading</h2>
            <dl className="sx-connections">
              <div><dt>Platform</dt><dd>{healthy ? "Online" : health === "checking" ? "Checking" : "Unavailable"}</dd></div>
              <div><dt>Trading mode</dt><dd>{mode}</dd></div>
              <div><dt>Claude</dt><dd>{claude}</dd></div>
              <div><dt>Model speech</dt><dd>{speechOrigin === "model_generated" ? "AI generated" : speechOrigin === "tool_verified" ? "Stored evidence" : speechOrigin === "scripted" ? "Scripted fallback" : speechOrigin}</dd></div>
              <div><dt>Alpaca paper broker</dt><dd>{alpaca}</dd></div>
              <div><dt>Internal simulation</dt><dd>{internalSimulationLabel}</dd></div>
              <div><dt>Live brokerage</dt><dd>{liveBroker}</dd></div>
            </dl>
            <p className="sx-note">Orders are simulated. Each reply identifies its source.</p>
            <p className="sx-note">Connections reflect this deployment. The internal virtual account has its own balance and ledger.</p>
          </section>
          <section className="sx-block">
            <h2>Recent work</h2>
            <PaperWorkEvents model={operations} limit={5} compact />
            <p className="sx-note" style={{ marginTop: 6 }}>
              Stored job events · refreshed every 30 seconds
            </p>
          </section>
          <section className="sx-block">
            <h2>Camera Controls</h2>
            <div className="sx-cam">
              <button type="button" aria-label="Pan left" onClick={() => nudge(36, 0)}>
                ‹
              </button>
              <button type="button" aria-label="Pan right" onClick={() => nudge(-36, 0)}>
                ›
              </button>
              <button type="button" aria-label="Pan up" onClick={() => nudge(0, 36)}>
                ⌃
              </button>
              <button type="button" aria-label="Pan down" onClick={() => nudge(0, -36)}>
                ⌄
              </button>
              <button type="button" aria-label="Zoom out" onClick={() => zoom(-0.15)}>
                −
              </button>
              <button type="button" aria-label="Zoom in" onClick={() => zoom(0.15)}>
                +
              </button>
              <button type="button" aria-label="Fit the floor" onClick={() => applyCamera("sky", "sky")}>
                ◎
              </button>
            </div>
            <div className="sx-presets">
              <button
                type="button"
                aria-label="Return to Sky View"
                aria-pressed={camera === "sky" && rail === "sky"}
                onClick={() => {
                  const next = returnToSky();
                  setShot(next.shot);
                  setCamera(next.camera);
                  setRail(next.rail);
                  setDeskOpen(false);
                }}
              >
                Sky View
              </button>
              <button type="button" aria-pressed={camera === "center"} onClick={() => applyCamera("center", "cameras")}>
                Center
              </button>
              <button type="button" aria-pressed={camera === "meeting"} onClick={() => applyCamera("meeting", "boardroom")}>
                Meeting
              </button>
              <button
                type="button"
                aria-pressed={camera === "trading"}
                title="Frame the trading desks. No order is sent."
                onClick={() => applyCamera("trading", "floor")}
              >
                Trading
              </button>
            </div>
          </section>
          <section className="sx-block">
            <h2>Floor zones</h2>
            <ul className="sx-zones">
              {ZONES.map((zone) => (
                <li key={zone.label} className="sx-zone">
                  <i className="swatch" style={{ background: zone.color }} />
                  {zone.label}
                </li>
              ))}
            </ul>
          </section>
        </aside>
      </div>

      <footer className="sx-foot">
        <div className="sx-who">
          <span className="sx-avatar" aria-hidden="true" />
          <div>
            <strong>Roads</strong>
            <p className="sx-k">SUPERVISOR-01 · AI Commander</p>
            <p className="sx-live">
              <i className="led" />
              {activity["SUPERVISOR-01"] ?? "Status pending"}
            </p>
          </div>
        </div>
        <div className="sx-focus">
          <Icon name="target" />
          <div>
            <p className="sx-k">Current Focus</p>
            <strong>Agency Coordination</strong>
          </div>
        </div>
        <div className="sx-event">
          <Icon name="calendar" />
          <div>
            <p className="sx-k">Next Event</p>
            <strong>Wednesday Boardroom</strong>
            <p className="sx-k">{boardroom}</p>
          </div>
        </div>
        <div className="sx-health">
          <Icon name="bars" />
          <div>
            <p className="sx-k">System Health</p>
            <div className="sx-bars" aria-hidden="true">
              {Array.from({ length: 12 }, (_, index) => (
                <i key={index} className={healthy ? "on" : ""} />
              ))}
            </div>
            <strong>{healthy ? "Online" : health === "Database down" ? "Service issue" : "Unknown"}</strong>
          </div>
        </div>
        <div className="sx-count">
          <Icon name="users" />
          <div>
            <p className="sx-k">AI Agents</p>
            <strong>
              {onlineAgents === null ? "Status pending" : `${onlineAgents} / ${registered || 10} online`}
            </strong>
          </div>
        </div>
        <div>
          <p className="sx-k">Trading Mode</p>
          <p className="sx-mode">
            <Icon name="monitor" />
            Simulation (Paper)
          </p>
        </div>
      </footer>

      {registryDown ? (
        <p className="vx-alert sx-alert" role="alert">
          Agent status is temporarily unavailable. Your workspace remains accessible.
        </p>
      ) : null}
    </div>
  );
}
