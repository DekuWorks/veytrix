import { API_BASE, noteStatus } from "./base";

export class ApiError extends Error {
  readonly status: number;
  readonly body: unknown;

  constructor(status: number, body: unknown) {
    super(`API request failed with status ${status}`);
    this.name = "ApiError";
    this.status = status;
    this.body = body;
  }
}

async function request<T>(
  path: string, init?: RequestInit, notifySignedOut = true,
): Promise<T> {
  const headers = new Headers(init?.headers);
  headers.set("Accept", "application/json");
  if (init?.body !== undefined) {
    headers.set("Content-Type", "application/json");
  }
  headers.set("X-Correlation-ID", crypto.randomUUID());
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers,
    credentials: "same-origin",
  });
  const text = await response.text();
  let body: unknown = null;
  if (text) {
    try {
      body = JSON.parse(text) as unknown;
    } catch {
      body = null;
    }
  }
  if (!response.ok) {
    if (notifySignedOut) noteStatus(response.status);
    throw new ApiError(response.status, body);
  }
  return body as T;
}

export function apiGet<T>(
  path: string, options?: { signal?: AbortSignal; notifySignedOut?: boolean },
): Promise<T> {
  const { notifySignedOut = true, ...init } = options ?? {};
  return request<T>(path, init, notifySignedOut);
}

export function apiPost<T>(
  path: string, payload: unknown, options?: { signal?: AbortSignal },
): Promise<T> {
  return request<T>(path, { ...options, method: "POST", body: JSON.stringify(payload) });
}

export function apiPatch<T>(path: string, payload: unknown): Promise<T> {
  return request<T>(path, { method: "PATCH", body: JSON.stringify(payload) });
}

export function apiDelete(path: string): Promise<void> {
  return request<void>(path, { method: "DELETE" });
}

export function errorDetail(body: unknown): string | null {
  if (typeof body !== "object" || body === null || !("detail" in body)) {
    return null;
  }
  const detail = (body as { detail: unknown }).detail;
  return typeof detail === "string" ? detail : null;
}
