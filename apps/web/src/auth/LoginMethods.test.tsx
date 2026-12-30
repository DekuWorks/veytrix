import { StrictMode } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AuthGate } from "./AuthGate";
import { LoginPage } from "./LoginPage";
import { readSsoCallback } from "./callback";

const fetchMock = vi.fn<typeof fetch>();
const EMPTY = { providers: [], phone_available: false };
const SIGNED_IN = { auth: "owner_session", signed_in: true };
const reply = (status: number, body: unknown) => new Response(JSON.stringify(body), { status });
const payload = (init?: RequestInit) => JSON.parse(String(init?.body ?? "{}"));

beforeEach(() => {
  fetchMock.mockReset(); vi.stubGlobal("fetch", fetchMock);
  window.history.replaceState(null, "", "/");
  window.localStorage.clear(); window.sessionStorage.clear();
});
afterEach(() => { vi.unstubAllGlobals(); window.history.replaceState(null, "", "/"); });

function gate() { return render(<AuthGate hosted><p>Private desk</p></AuthGate>); }
function enterCode(value = "123456") {
  fireEvent.change(screen.getByLabelText("Authenticator code"), { target: { value } });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
}

describe("sign-in choices", () => {
  it("hides unconfigured providers and makes password visibility accessible", async () => {
    fetchMock.mockResolvedValue(reply(200, EMPTY));
    render(<LoginPage onSignedIn={vi.fn()} />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(screen.queryByRole("button", { name: /Google|Apple|Text a code/ })).not.toBeInTheDocument();
    const password = screen.getByLabelText("Password");
    expect(password).toHaveAttribute("type", "password");
    fireEvent.click(screen.getByRole("button", { name: "Show password" }));
    expect(password).toHaveAttribute("type", "text");
    expect(screen.getByRole("button", { name: "Hide password" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByLabelText("Authenticator code")).toHaveAccessibleDescription(/authenticator app/);
  });

  it("shows only configured choices and never asks for a caller-supplied phone number", async () => {
    fetchMock.mockResolvedValue(reply(200, { providers: ["google", "apple"], phone_available: true }));
    render(<LoginPage onSignedIn={vi.fn()} />);
    expect(await screen.findByRole("button", { name: "Continue with Google" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Continue with Apple" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Text a code to my phone" })).toBeVisible();
    expect(screen.queryByLabelText(/phone number/i)).not.toBeInTheDocument();
  });

  it("requires SMS approval followed by a separate authenticator", async () => {
    fetchMock.mockImplementation(async (_input, init) => {
      switch (payload(init).intent) {
        case "options": return reply(200, { providers: [], phone_available: true });
        case "phone_start": return reply(200, { requires_phone_code: true });
        case "phone_verify": return reply(200, { requires_authenticator: true });
        case "sso_totp": return reply(200, SIGNED_IN);
        default: return reply(401, {});
      }
    });
    gate();
    fireEvent.click(await screen.findByRole("button", { name: "Text a code to my phone" }));
    const sms = await screen.findByLabelText("Text message code");
    expect(sms).toHaveFocus();
    fireEvent.change(sms, { target: { value: "234 567" } });
    fireEvent.click(screen.getByRole("button", { name: "Verify text message" }));
    expect(await screen.findByLabelText("Authenticator code")).toHaveValue("");
    expect(screen.queryByText("Private desk")).not.toBeInTheDocument();
    enterCode("345678");
    expect(await screen.findByText("Private desk")).toBeVisible();
    const bodies = fetchMock.mock.calls.map(([, init]) => payload(init));
    expect(bodies).toContainEqual({ intent: "phone_start" });
    expect(bodies).toContainEqual({ intent: "phone_verify", code: "234567" });
    expect(bodies).toContainEqual({ intent: "sso_totp", code: "345678" });
    expect(bodies.some((body) => "phone" in body || "verification_sid" in body)).toBe(false);
  });
});

describe("provider return", () => {
  it("clears the URL and exchanges a code once under Strict Mode", async () => {
    window.history.replaceState(null, "", "/auth/callback/google?code=private-code&state=long-random-state-for-test");
    fetchMock.mockImplementation(async (_input, init) => {
      if (payload(init).intent === "options") return reply(200, EMPTY);
      if (payload(init).intent === "sso_callback") {
        expect(window.location.search).toBe("");
        return reply(200, { requires_authenticator: true });
      }
      if (payload(init).intent === "sso_totp") return reply(200, SIGNED_IN);
      return reply(401, {});
    });
    render(<StrictMode><AuthGate hosted><p>Private desk</p></AuthGate></StrictMode>);
    expect(await screen.findByText("One more step: your authenticator")).toBeVisible();
    expect(screen.queryByLabelText("Password")).not.toBeInTheDocument();
    expect(screen.queryByText("Private desk")).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.filter(([, init]) => payload(init).intent === "sso_callback")).toHaveLength(1);
    expect(window.location.pathname).toBe("/");
    expect(window.localStorage.length).toBe(0); expect(window.sessionStorage.length).toBe(0);
    enterCode();
    expect(await screen.findByText("Private desk")).toBeVisible();
  });

  it("does not exchange cancelled or duplicate callback parameters", async () => {
    window.history.replaceState(null, "", "/auth/callback/apple?error=access_denied&state=long-random-state-for-test");
    fetchMock.mockResolvedValue(reply(200, EMPTY));
    gate();
    expect(await screen.findByRole("alert")).toHaveTextContent("cancelled");
    expect(window.location.search).toBe("");
    expect(fetchMock.mock.calls.every(([, init]) => payload(init).intent === "options")).toBe(true);
    expect(readSsoCallback({ pathname: "/auth/callback/google",
      search: "?code=a&code=b&state=long-random-state-for-test" })?.code).toBeNull();
  });

  it("returns to password entry when the proof expires", async () => {
    window.history.replaceState(null, "", "/auth/callback/google?code=private-code&state=long-random-state-for-test");
    fetchMock.mockImplementation(async (_input, init) => {
      if (payload(init).intent === "options") return reply(200, EMPTY);
      if (payload(init).intent === "sso_callback") return reply(200, { requires_authenticator: true });
      return reply(401, { detail: "Start again.", restart_sign_in: true });
    });
    gate(); await screen.findByText("One more step: your authenticator");
    enterCode();
    expect(await screen.findByRole("alert")).toHaveTextContent("Start again");
    expect(screen.getByLabelText("Password")).toBeVisible();
    expect(screen.queryByText("Private desk")).not.toBeInTheDocument();
  });
});
