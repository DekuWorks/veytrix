import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { NavLink, useLocation } from "react-router-dom";
import { HOSTED_BUILD } from "../api/base";
import { SignOutButton } from "../auth/SignOutButton";
import { AUTH_NOTICE, HOSTED_AUTH_NOTICE } from "../content";

const LINKS = [
  { to: "/", label: "Overview", end: true },
  { to: "/sanctum", label: "Sanctum", end: false },
  { to: "/worldview", label: "Worldview", end: false },
  { to: "/agency", label: "Agency", end: false },
  { to: "/supervisor", label: "Supervisor", end: false },
  { to: "/market", label: "Market", end: false },
  { to: "/quant", label: "Quant", end: false },
  { to: "/strategy", label: "Strategy", end: false },
  { to: "/scheduler", label: "Scheduler", end: false },
  { to: "/events", label: "Events", end: false },
  { to: "/risk", label: "Risk", end: true },
  { to: "/risk-log", label: "Risk log", end: false },
  { to: "/portfolio", label: "Portfolio", end: false },
  { to: "/reconciliation", label: "Reconciliation", end: false },
  { to: "/research", label: "Research", end: false },
  { to: "/audit", label: "Audit", end: false },
  { to: "/treasury", label: "Treasury", end: false },
  { to: "/system", label: "System", end: false },
  { to: "/settings", label: "Settings", end: false },
  { to: "/live-gate", label: "Live gate", end: false },
  { to: "/paper-swaps", label: "Paper swaps", end: false },
  { to: "/futures", label: "Futures", end: false },
] as const;

type AppShellProps = {
  children: ReactNode;
};

function useIsMobile(): boolean {
  const [matches, setMatches] = useState(() => window.matchMedia("(max-width: 1023px)").matches);

  useEffect(() => {
    const media = window.matchMedia("(max-width: 1023px)");
    const onChange = () => setMatches(media.matches);
    onChange();
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, []);

  return matches;
}

export function AppShell({ children }: AppShellProps) {
  const isMobile = useIsMobile();
  const [open, setOpen] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const location = useLocation();
  const menuRef = useRef<HTMLButtonElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const drawerRef = useRef<HTMLElement>(null);
  const previousPath = useRef(location.pathname);
  const restoreMenuFocus = useRef(false);
  const previousMobile = useRef(isMobile);
  const titleId = useId();
  const modalOpen = isMobile && open;

  useEffect(() => {
    if (previousMobile.current && !isMobile && open) {
      setOpen(false);
      drawerRef.current?.querySelector<HTMLElement>('[aria-current="page"]')?.focus();
    }
    previousMobile.current = isMobile;
  }, [isMobile, open]);

  function closeDrawer() {
    restoreMenuFocus.current = true;
    setOpen(false);
  }

  useEffect(() => {
    if (!open) {
      if (restoreMenuFocus.current) {
        menuRef.current?.focus();
        restoreMenuFocus.current = false;
      }
      return undefined;
    }
    const previousOverflow = document.body.style.overflow;
    if (isMobile) {
      document.body.style.overflow = "hidden";
      closeRef.current?.focus();
    }
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        restoreMenuFocus.current = true;
        setOpen(false);
      }
      if (event.key === "Tab" && isMobile) {
        const items = drawerRef.current?.querySelectorAll<HTMLElement>(
          'a[href], button:not(:disabled):not([data-desktop-only])',
        );
        const first = items?.[0];
        const last = items?.[items.length - 1];
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last?.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first?.focus();
        }
      }
    }
    window.addEventListener("keydown", onKey);
    return () => {
      document.body.style.overflow = previousOverflow;
      window.removeEventListener("keydown", onKey);
    };
  }, [open, isMobile]);

  useEffect(() => {
    if (previousPath.current !== location.pathname) {
      setOpen(false);
      previousPath.current = location.pathname;
    }
    return undefined;
  }, [location.pathname]);

  const drawerHidden = isMobile && !open;

  return (
    <div className="vx-shell min-h-screen bg-obsidian text-ink">
      <a className="skip-link" href="#main">
        Skip to content
      </a>
      <div className="lg:grid lg:grid-cols-[auto_minmax(0,1fr)]">
        {modalOpen ? (
          <button
            type="button"
            className="fixed inset-0 z-20 bg-black/60 lg:hidden"
            aria-label="Dismiss navigation backdrop"
            tabIndex={-1}
            aria-hidden="true"
            onClick={closeDrawer}
          />
        ) : null}
        <aside
          ref={drawerRef}
          id="primary-nav"
          className={`vx-sidebar fixed inset-y-0 left-0 z-30 flex flex-col border-r border-line bg-panel transition-transform lg:sticky lg:top-0 ${
            open ? "translate-x-0" : "-translate-x-full lg:translate-x-0"
          } ${collapsed ? "lg:w-20" : "lg:w-60"}`}
          aria-hidden={drawerHidden ? true : undefined}
          role={isMobile && open ? "dialog" : undefined}
          aria-modal={isMobile && open ? true : undefined}
          aria-labelledby={isMobile && open ? titleId : undefined}
          inert={drawerHidden ? true : undefined}
        >
          <div className="flex shrink-0 items-start justify-between gap-3 border-b border-line px-4 py-4">
            <div className="min-w-0">
              <p id={titleId} className="vx-kicker">
                <span aria-hidden="true" className={collapsed ? "hidden lg:inline" : "hidden"}>V</span>
                <span className={collapsed ? "lg:sr-only" : undefined}>Veytrix</span>
              </p>
              <p className={`mt-1 text-sm text-muted ${collapsed ? "lg:sr-only" : ""}`}>
                Your private workspace
              </p>
            </div>
            <button
              ref={closeRef}
              type="button"
              className="vx-btn lg:hidden"
              aria-label="Close navigation"
              onClick={closeDrawer}
            >
              Close
            </button>
          </div>
          <nav aria-label="Primary" className="flex min-h-0 flex-1 flex-col gap-1 overflow-y-auto p-3">
            {LINKS.map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                aria-label={item.label}
                title={collapsed ? item.label : undefined}
                onClick={() => {
                  if (location.pathname === item.to) closeDrawer();
                  else setOpen(false);
                }}
                className="vx-nav-link"
              >
                <span aria-hidden="true" className={collapsed ? "hidden lg:inline" : "hidden"}>
                  {item.label.slice(0, 1)}
                </span>
                <span className={collapsed ? "lg:sr-only" : undefined}>{item.label}</span>
              </NavLink>
            ))}
            <button
              type="button"
              className="vx-btn mt-3 hidden shrink-0 lg:inline-flex"
              data-desktop-only="true"
              aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
              title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
              aria-pressed={collapsed}
              onClick={() => setCollapsed((value) => !value)}
            >
              <span aria-hidden="true">{collapsed ? "»" : "«"}</span>
              <span className={collapsed ? "sr-only" : undefined}>Collapse sidebar</span>
            </button>
          </nav>
        </aside>
        <div className="min-w-0" inert={modalOpen ? true : undefined}>
          <header className="vx-shell-header">
            <button
              ref={menuRef}
              type="button"
              className="vx-btn vx-menu-button lg:hidden"
              aria-label="Open navigation"
              aria-expanded={open}
              aria-controls="primary-nav"
              onClick={() => setOpen(true)}
            >
              <svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round">
                <path d="M4 6h16M4 12h16M4 18h16" />
              </svg>
            </button>
            <div className="vx-shell-brand">
              <p className="font-semibold tracking-wide">Veytrix</p>
              <p className="text-xs text-muted">Private research desk</p>
            </div>
            <SignOutButton />
          </header>
          <main id="main" tabIndex={-1} className="vx-main mx-auto max-w-6xl outline-none">
            {children}
          </main>
          <footer className="vx-shell-footer space-y-2 border-t border-line text-sm text-muted">
            <p>{HOSTED_BUILD ? HOSTED_AUTH_NOTICE : AUTH_NOTICE}</p>
            <details>
              <summary className="cursor-pointer py-2">Chart credits</summary>
              <p>
                Charts use{" "}
                <a
                  className="text-jade-2 underline"
                  href="https://github.com/tradingview/lightweight-charts/blob/master/LICENSE"
                >
                  TradingView Lightweight Charts
                </a>{" "}
                {`5.2.1 (Apache-2.0). This is not TradingView's proprietary Charting Library.`}
              </p>
            </details>
          </footer>
        </div>
      </div>
    </div>
  );
}
