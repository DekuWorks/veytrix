/**
 * Where the API lives. An empty value means "this site": the hosted build is served
 * by nginx, which passes /api to the private API. Only that build has a login.
 */
export const API_BASE = import.meta.env.VITE_API_BASE_URL ?? "http://127.0.0.1:8000";

export const HOSTED_BUILD = API_BASE === "";

export const SIGNED_OUT_EVENT = "veytrix:signed-out";

/** Call for every API response. A 401 means the session ended, so the login page returns. */
export function noteStatus(status: number): void {
  if (status === 401) {
    window.dispatchEvent(new Event(SIGNED_OUT_EVENT));
  }
}
