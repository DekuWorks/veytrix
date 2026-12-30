import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { API_BASE, HOSTED_BUILD, SIGNED_OUT_EVENT } from "../api/base";
import { apiGet } from "../api/client";
import { sendMessageStream } from "../comms/api";
import { AuthGate } from "./AuthGate";
import { SignOutButton } from "./SignOutButton";

const fetchMock = vi.fn<typeof fetch>();

function reply(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status });
}

const SIGNED_IN = { auth: "owner_session", signed_in: true, expires_at: "2026-12-30T00:00:00Z" };

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) => {
    if (init?.body && JSON.parse(String(init.body)).intent === "options") {
      return Promise.resolve(reply(200, { providers: [], phone_available: false }));
    }
    return fetchMock(input, init);
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function gate() {
  return render(
    <AuthGate hosted>
      <p>Private desk</p>
    </AuthGate>,
  );
}

function fillIn() {
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: "a long phrase" } });
  fireEvent.change(screen.getByLabelText("Authenticator code"), { target: { value: "123 456" } });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
}

describe("AuthGate", () => {
  it("leaves the local build alone and asks the API nothing", () => {
    expect(API_BASE).toBe("http://127.0.0.1:8000");
    expect(HOSTED_BUILD).toBe(false);
    render(
      <AuthGate>
        <p>Private desk</p>
        <SignOutButton />
      </AuthGate>,
    );

    expect(screen.getByText("Private desk")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Sign out" })).not.toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("shows the desk only after a successful sign-in", async () => {
    fetchMock.mockResolvedValueOnce(reply(401, { detail: "Sign in to continue." }));
    gate();
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(screen.queryByText("Private desk")).not.toBeInTheDocument();

    fetchMock.mockResolvedValueOnce(reply(200, SIGNED_IN));
    fillIn();
    expect(await screen.findByText("Private desk")).toBeInTheDocument();

    const [url, init] = fetchMock.mock.calls.find(([, request]) =>
      request?.body && "password" in JSON.parse(String(request.body)),
    ) ?? [];
    expect(url).toBe("http://127.0.0.1:8000/api/v1/auth/login");
    expect(init?.credentials).toBe("same-origin");
    expect(JSON.parse(String(init?.body))).toEqual({ password: "a long phrase", code: "123456" });
  });

  it("shows the refusal, clears the used code, and stays on the login page", async () => {
    fetchMock.mockResolvedValueOnce(reply(401, {}));
    gate();
    await screen.findByRole("heading", { name: "Sign in" });

    fetchMock.mockResolvedValueOnce(
      reply(401, { detail: "That password and code were not accepted." }),
    );
    fillIn();
    expect(await screen.findByRole("alert")).toHaveTextContent("were not accepted");
    expect(screen.getByLabelText("Authenticator code")).toHaveValue("");
    expect(screen.getByLabelText("Authenticator code")).toHaveFocus();
    expect(screen.queryByText("Private desk")).not.toBeInTheDocument();
  });

  it("does not show the desk when the API cannot be reached, and can retry", async () => {
    fetchMock.mockRejectedValueOnce(new TypeError("offline"));
    gate();
    expect(await screen.findByRole("alert")).toHaveTextContent("could not be reached");
    expect(screen.queryByText("Private desk")).not.toBeInTheDocument();

    fetchMock.mockResolvedValueOnce(reply(200, SIGNED_IN));
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Private desk")).toBeInTheDocument();
  });

  it("returns to the login page when any request finds the session ended", async () => {
    fetchMock.mockResolvedValueOnce(reply(200, SIGNED_IN));
    gate();
    await screen.findByText("Private desk");

    fetchMock.mockResolvedValueOnce(reply(401, {}));
    await act(async () => {
      await apiGet("/api/v1/diagnostics").catch(() => undefined);
    });
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
  });

  it("ignores an old successful session check after a sign-out event", async () => {
    let complete: (response: Response) => void = () => undefined;
    fetchMock.mockImplementationOnce(() => new Promise((resolve) => { complete = resolve; }));
    gate();
    act(() => window.dispatchEvent(new Event(SIGNED_OUT_EVENT)));
    await screen.findByRole("heading", { name: "Sign in" });
    await act(async () => { complete(reply(200, SIGNED_IN)); });
    expect(screen.queryByText("Private desk")).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Sign in" })).toBeVisible();
  });

  it("ignores an old 401 session check after a newer login succeeds", async () => {
    let complete: (response: Response) => void = () => undefined;
    fetchMock.mockImplementationOnce(() => new Promise((resolve) => { complete = resolve; }));
    gate();
    act(() => window.dispatchEvent(new Event(SIGNED_OUT_EVENT)));
    await screen.findByRole("heading", { name: "Sign in" });
    fetchMock.mockResolvedValueOnce(reply(200, SIGNED_IN));
    fillIn();
    await screen.findByText("Private desk");
    await act(async () => { complete(reply(401, { detail: "Old session ended." })); });
    expect(screen.getByText("Private desk")).toBeVisible();
    expect(screen.queryByRole("heading", { name: "Sign in" })).not.toBeInTheDocument();
  });

  it("sends the cookie on the chat stream and notices an ended session there too", async () => {
    fetchMock.mockResolvedValueOnce(reply(200, SIGNED_IN));
    gate();
    await screen.findByText("Private desk");

    fetchMock.mockResolvedValueOnce(reply(401, {}));
    await act(async () => {
      await sendMessageStream("c1", "Hello", { onChunk: () => undefined }).catch(() => undefined);
    });
    expect(fetchMock.mock.calls[1]?.[1]?.credentials).toBe("same-origin");
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
  });
});

describe("SignOutButton", () => {
  it("signs out on the server before showing the login page", async () => {
    fetchMock.mockResolvedValueOnce(reply(200, SIGNED_IN));
    render(
      <AuthGate hosted>
        <SignOutButton hosted />
      </AuthGate>,
    );
    const button = await screen.findByRole("button", { name: "Sign out" });

    fetchMock.mockRejectedValueOnce(new TypeError("offline"));
    fireEvent.click(button);
    expect(await screen.findByRole("alert")).toHaveTextContent("Still signed in");

    fetchMock.mockResolvedValueOnce(reply(200, { ...SIGNED_IN, signed_in: false }));
    fireEvent.click(button);
    await waitFor(() => expect(screen.getByRole("heading", { name: "Sign in" })).toBeVisible());
    expect(fetchMock.mock.calls[2]?.[0]).toContain("/api/v1/auth/logout");
  });
});
