export type SsoProvider = "google" | "apple";

export type SsoCallback = {
  provider: SsoProvider;
  code: string | null;
  state: string | null;
};

/** Read once into memory. No provider token or code is put in browser storage. */
export function readSsoCallback(location: Pick<Location, "pathname" | "search">): SsoCallback | null {
  const provider = location.pathname === "/auth/callback/google"
    ? "google"
    : location.pathname === "/auth/callback/apple" ? "apple" : null;
  if (!provider) return null;
  const query = new URLSearchParams(location.search);
  const code = query.getAll("code");
  const state = query.getAll("state");
  const valid = !query.has("error") && code.length === 1 && state.length === 1
    && code[0].length > 0 && code[0].length <= 4096
    && state[0].length >= 20 && state[0].length <= 128;
  return { provider, code: valid ? code[0] : null, state: valid ? state[0] : null };
}
