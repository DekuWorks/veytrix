import { afterEach, describe, expect, it, vi } from "vitest";
import { authPost, AUTH_REQUEST_TIMEOUT_MS } from "./request";

afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

describe("auth request deadline", () => {
  it("aborts a dropped response, does not retry, and ignores a late success", async () => {
    vi.useFakeTimers();
    let complete: (response: Response) => void = () => undefined;
    let signal: AbortSignal | undefined;
    const fetchMock = vi.fn<typeof fetch>().mockImplementation((_input, init) => {
      signal = init?.signal ?? undefined;
      return new Promise<Response>((resolve) => { complete = resolve; });
    });
    vi.stubGlobal("fetch", fetchMock);
    const pending = authPost("/api/v1/auth/login", { intent: "phone_start" });
    const rejected = expect(pending).rejects.toThrow("timed out");
    await vi.advanceTimersByTimeAsync(AUTH_REQUEST_TIMEOUT_MS);
    await rejected;
    expect(signal?.aborted).toBe(true);
    expect(fetchMock).toHaveBeenCalledOnce();
    complete(new Response(JSON.stringify({ requires_phone_code: true }), { status: 200 }));
    await Promise.resolve();
    await expect(pending).rejects.toThrow("timed out");
  });

  it("clears the deadline after a normal response", async () => {
    vi.useFakeTimers();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ providers: [] }), { status: 200 }),
    ));
    await expect(authPost("/api/v1/auth/login", { intent: "options" }))
      .resolves.toEqual({ providers: [] });
    expect(vi.getTimerCount()).toBe(0);
  });
});
