import { useState } from "react";
import { HOSTED_BUILD, SIGNED_OUT_EVENT } from "../api/base";
import { authPost } from "./request";
import type { SessionStatus } from "../api/types";

type SignOutButtonProps = {
  hosted?: boolean;
};

export function SignOutButton({ hosted = HOSTED_BUILD }: SignOutButtonProps) {
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  if (!hosted) {
    return null;
  }

  async function signOut() {
    if (busy) return;
    setBusy(true);
    setFailed(false);
    try {
      await authPost<SessionStatus>("/api/v1/auth/logout", {});
      window.dispatchEvent(new Event(SIGNED_OUT_EVENT));
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="ml-auto flex min-w-0 flex-wrap items-center gap-3">
      {failed ? (
        <span role="alert" className="text-sm text-danger">
          Still signed in. Try again.
        </span>
      ) : null}
      <button type="button" className="vx-btn min-h-11" disabled={busy}
        onClick={() => void signOut()}>
        {busy ? "Signing out…" : "Sign out"}
      </button>
    </div>
  );
}
