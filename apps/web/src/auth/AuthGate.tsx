import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { HOSTED_BUILD, SIGNED_OUT_EVENT } from "../api/base";
import { ApiError } from "../api/client";
import type { SessionStatus } from "../api/types";
import { LoginPage } from "./LoginPage";
import { readSsoCallback } from "./callback";
import { authGet } from "./request";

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
  const callback = useRef(hosted ? readSsoCallback(window.location) : null);
  const [state, setState] = useState<GateState>(
    hosted ? (callback.current ? "signed-out" : "checking") : "signed-in",
  );
  const previousState = useRef(state);
  const generation = useRef(0);

  useLayoutEffect(() => {
    if (callback.current) {
      // Erase authorization parameters before the callback request or any user action.
      window.history.replaceState(null, "", "/");
      window.dispatchEvent(new PopStateEvent("popstate"));
    }
  }, []);

  useEffect(() => {
    const previous = previousState.current;
    previousState.current = state;
    if (previous === state) return;
    let target: HTMLElement | null = null;
    if (state === "signed-in") {
      target = document.querySelector("#main-content h1, main h1, #main-content, main");
    } else if (state === "signed-out") {
      target = document.getElementById(previous === "signed-in" ? "owner-password" : "sign-in-title");
    } else if (state === "unreachable") {
      target = document.getElementById("auth-retry");
    }
    if (target) {
      if (!target.matches("input, button, a[href], [tabindex]")) target.tabIndex = -1;
      target.focus();
    }
  }, [state]);

  const check = useCallback(() => {
    const started = ++generation.current;
    setState("checking");
    // This probe handles its own 401 under the generation guard. An old probe
    // must not dispatch a global sign-out after a newer login has succeeded.
    authGet<SessionStatus>("/api/v1/auth/session", false)
      .then((status) => {
        if (started === generation.current) {
          setState(status.signed_in ? "signed-in" : "signed-out");
        }
      })
      .catch((error: unknown) => {
        if (started === generation.current) {
          setState(error instanceof ApiError && error.status === 401 ? "signed-out" : "unreachable");
        }
      });
  }, []);

  useEffect(() => {
    if (!hosted) {
      return undefined;
    }
    const onSignedOut = () => {
      generation.current += 1;
      setState("signed-out");
    };
    window.addEventListener(SIGNED_OUT_EVENT, onSignedOut);
    if (!callback.current) check();
    return () => {
      generation.current += 1;
      window.removeEventListener(SIGNED_OUT_EVENT, onSignedOut);
    };
  }, [check, hosted]);

  if (state === "signed-in") {
    return children;
  }
  if (state === "signed-out") {
    return <LoginPage callback={callback.current} onSignedIn={() => {
      generation.current += 1;
      callback.current = null;
      setState("signed-in");
    }} />;
  }
  return (
    <main className="grid min-h-screen place-items-center bg-obsidian px-4 text-ink">
      {state === "checking" ? (
        <p className="text-sm text-muted" role="status">Checking your session.</p>
      ) : (
        <div className="grid max-w-sm gap-4">
          <p className="vx-alert" role="alert">
            Veytrix could not be reached. Nothing was changed.
          </p>
          <button type="button" className="vx-btn" id="auth-retry" onClick={check}>
            Try again
          </button>
        </div>
      )}
    </main>
  );
}
