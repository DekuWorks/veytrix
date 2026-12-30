import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppRoutes } from "../App";
import { AppShell } from "./AppShell";

vi.mock("../api/client", () => ({
  apiGet: vi.fn(() => new Promise(() => undefined)),
}));

describe("dashboard shell", () => {
  afterEach(() => vi.restoreAllMocks());
  it("exposes the skip link, current page, and unfinished sections", () => {
    render(
      <MemoryRouter initialEntries={["/market"]}>
        <AppRoutes />
      </MemoryRouter>,
    );

    expect(screen.getByRole("link", { name: "Skip to content" })).toHaveAttribute("href", "#main");
    expect(screen.getByRole("link", { name: "Market" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("link", { name: "Quant" })).toHaveAttribute("href", "/quant");
    expect(screen.getByRole("link", { name: "Events" })).toHaveAttribute("href", "/events");
    expect(screen.getByRole("link", { name: "Overview" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Sanctum" })).toHaveAttribute("href", "/sanctum");
    expect(screen.getByRole("link", { name: "Risk" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Portfolio" })).toHaveAttribute("href", "/portfolio");
    expect(screen.getByRole("link", { name: "Research" })).toHaveAttribute("href", "/research");
    expect(screen.getByRole("link", { name: "Audit" })).toHaveAttribute("href", "/audit");
    expect(screen.getByRole("link", { name: "Treasury" })).toHaveAttribute("href", "/treasury");
    expect(screen.getByRole("link", { name: "System" })).toHaveAttribute("href", "/system");
    expect(screen.getByRole("link", { name: "Settings" })).toHaveAttribute("href", "/settings");
    expect(screen.queryByRole("button", { name: /not built/i })).not.toBeInTheDocument();
  });

  it("closes the navigation drawer when Escape is pressed", () => {
    render(
      <MemoryRouter initialEntries={["/risk"]}>
        <AppRoutes />
      </MemoryRouter>,
    );

    const menu = screen.getByRole("button", { name: "Open navigation" });
    fireEvent.click(menu);
    expect(menu).toHaveAttribute("aria-expanded", "true");
    fireEvent.keyDown(window, { key: "Escape" });
    expect(menu).toHaveAttribute("aria-expanded", "false");
  });

  it("contains keyboard focus in the phone drawer and restores it when closed", () => {
    vi.spyOn(window, "matchMedia").mockReturnValue({
      matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn(),
    } as unknown as MediaQueryList);
    render(<MemoryRouter><AppShell><h1>Workspace</h1></AppShell></MemoryRouter>);
    const menu = screen.getByRole("button", { name: "Open navigation" });
    fireEvent.click(menu);
    const dialog = screen.getByRole("dialog", { name: "Veytrix" });
    const close = within(dialog).getByRole("button", { name: "Close navigation" });
    expect(close).toHaveFocus();
    expect(document.getElementById("main")?.parentElement).toHaveAttribute("inert");
    fireEvent.keyDown(close, { key: "Tab", shiftKey: true });
    expect(within(dialog).getByRole("link", { name: "Futures" })).toHaveFocus();
    fireEvent.keyDown(document.activeElement!, { key: "Tab" });
    expect(close).toHaveFocus();
    fireEvent.keyDown(close, { key: "Escape" });
    expect(menu).toHaveFocus();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(document.getElementById("main")?.parentElement).not.toHaveAttribute("inert");
    expect(document.body.style.overflow).toBe("");
    fireEvent.click(menu);
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("link", { name: "Overview" }));
    expect(menu).toHaveFocus();
    expect(menu).toHaveAttribute("aria-expanded", "false");
  });

  it("moves focus to the new page when entering and leaving Sanctum", async () => {
    render(<MemoryRouter initialEntries={["/risk"]}><AppRoutes /></MemoryRouter>);
    fireEvent.click(screen.getByRole("link", { name: "Sanctum" }));
    await waitFor(() => expect(document.getElementById("sanctum-content")).toHaveFocus());
    fireEvent.click(screen.getByRole("link", { name: "VEYTRIX" }));
    await waitFor(() => expect(document.getElementById("main")).toHaveFocus());
  });
});
