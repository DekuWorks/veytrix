import { useState } from "react";
import { HOSTED_BUILD, SIGNED_OUT_EVENT } from "../api/base";
import { apiPost } from "../api/client";
import type { SessionStatus } from "../api/types";

type SignOutButtonProps = {
  hosted?: boolean;
};

export function SignOutButton({ hosted = HOSTED_BUILD }: SignOutButtonProps) {
  const [failed, setFailed] = useState(false);
  if (!hosted) {
    return null;
  }

  async function signOut() {
    setFailed(false);
    try {
      await apiPost<SessionStatus>("/api/v1/auth/logout", {});
      window.dispatchEvent(new Event(SIGNED_OUT_EVENT));
    } catch {
      setFailed(true);
    }
  }

  return (
    <div className="ml-auto flex items-center gap-3">
      {failed ? (
        <span role="alert" className="text-sm text-danger">
          Still signed in. Try again.
        </span>
      ) : null}
      <button type="button" className="vx-btn" onClick={() => void signOut()}>
        Sign out
      </button>
    </div>
  );
}
