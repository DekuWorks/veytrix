import { apiGet, apiPost } from "../api/client";

export const AUTH_REQUEST_TIMEOUT_MS = 30_000;

/** One attempt, with a browser deadline. A late result cannot advance the UI. */
async function bounded<T>(send: (signal: AbortSignal) => Promise<T>): Promise<T> {
  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  const deadline = new Promise<never>((_resolve, reject) => {
    timer = setTimeout(() => {
      controller.abort();
      reject(new Error("Sign-in request timed out."));
    }, AUTH_REQUEST_TIMEOUT_MS);
  });
  try {
    return await Promise.race([send(controller.signal), deadline]);
  } finally {
    clearTimeout(timer);
  }
}

export function authPost<T>(path: string, payload: unknown): Promise<T> {
  return bounded((signal) => apiPost<T>(path, payload, { signal }));
}

export function authGet<T>(path: string, notifySignedOut = true): Promise<T> {
  return bounded((signal) => apiGet<T>(path, { signal, notifySignedOut }));
}
