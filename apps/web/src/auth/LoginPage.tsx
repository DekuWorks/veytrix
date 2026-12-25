import { useEffect, useState, type FormEvent } from "react";
import { ApiError, apiPost, errorDetail } from "../api/client";
import type { SessionStatus } from "../api/types";

const UNREACHABLE = "Veytrix could not be reached. Check your connection, then try again.";

type LoginPageProps = {
  onSignedIn: () => void;
};

export function LoginPage({ onSignedIn }: LoginPageProps) {
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    document.title = "Sign in · Veytrix";
  }, []);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) {
      return;
    }
    setBusy(true);
    setProblem(null);
    try {
      const status = await apiPost<SessionStatus>("/api/v1/auth/login", { password, code });
      if (status.signed_in) {
        onSignedIn();
        return;
      }
      setProblem(UNREACHABLE);
    } catch (error) {
      const detail = error instanceof ApiError ? errorDetail(error.body) : null;
      setProblem(detail ?? UNREACHABLE);
      setCode("");
    }
    setBusy(false);
  }

  const ready = password.length > 0 && code.length === 6;

  return (
    <main className="grid min-h-screen place-items-center bg-obsidian px-4 py-10 text-ink">
      <form className="vx-card grid w-full max-w-sm gap-4" onSubmit={onSubmit}>
        <div>
          <p className="vx-kicker">Veytrix</p>
          <h1 className="vx-title">Sign in</h1>
          <p className="vx-copy">Private paper-trading desk for one owner.</p>
        </div>
        {/* iPhone Safari zooms the page when a field under 16px is tapped, so these use text-base. */}
        <label className="grid gap-1 text-sm">
          Password
          <input
            className="vx-field text-base"
            type="password"
            name="password"
            autoComplete="current-password"
            autoFocus
            required
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
        </label>
        <label className="grid gap-1 text-sm">
          Authenticator code
          <input
            className="vx-field font-mono text-base"
            name="code"
            autoComplete="one-time-code"
            inputMode="numeric"
            pattern="[0-9]{6}"
            required
            value={code}
            onChange={(event) => setCode(event.target.value.replace(/\D/g, "").slice(0, 6))}
          />
        </label>
        {problem !== null ? (
          <p className="vx-alert" role="alert">
            {problem}
          </p>
        ) : null}
        <button type="submit" className="vx-btn" disabled={busy || !ready}>
          {busy ? "Signing in" : "Sign in"}
        </button>
      </form>
    </main>
  );
}
