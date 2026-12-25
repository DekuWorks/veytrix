import { useCallback, useEffect, useState, type ReactNode } from "react";
import { HOSTED_BUILD, SIGNED_OUT_EVENT } from "../api/base";
import { ApiError, apiGet } from "../api/client";
import type { SessionStatus } from "../api/types";
import { LoginPage } from "./LoginPage";

type GateState = "checking" | "signed-out" | "signed-in" | "unreachable";

type AuthGateProps = {
  children: ReactNode;
  hosted?: boolean;
};

/**
 * Decides which screen to show. The API is what protects the data: it refuses every
 * request without a session, whatever this component does.
 */
export function AuthGate({ children, hosted = HOSTED_BUILD }: AuthGateProps) {
  const [state, setState] = useState<GateState>(hosted ? "checking" : "signed-in");

  const check = useCallback(() => {
    setState("checking");
    apiGet<SessionStatus>("/api/v1/auth/session")
      .then((status) => setState(status.signed_in ? "signed-in" : "signed-out"))
      .catch((error: unknown) => {
        setState(error instanceof ApiError && error.status === 401 ? "signed-out" : "unreachable");
      });
  }, []);

  useEffect(() => {
    if (!hosted) {
      return undefined;
    }
    const onSignedOut = () => setState("signed-out");
    window.addEventListener(SIGNED_OUT_EVENT, onSignedOut);
    check();
    return () => window.removeEventListener(SIGNED_OUT_EVENT, onSignedOut);
  }, [check, hosted]);

  if (state === "signed-in") {
    return children;
  }
  if (state === "signed-out") {
    return <LoginPage onSignedIn={() => setState("signed-in")} />;
  }
  return (
    <main className="grid min-h-screen place-items-center bg-obsidian px-4 text-ink">
      {state === "checking" ? (
        <p className="text-sm text-muted">Checking your session.</p>
      ) : (
        <div className="grid max-w-sm gap-4">
          <p className="vx-alert" role="alert">
            Veytrix could not be reached. Nothing was changed.
          </p>
          <button type="button" className="vx-btn" onClick={check}>
            Try again
          </button>
        </div>
      )}
    </main>
  );
}
