import { useEffect, useState } from "react";
import { dateLabel, readable } from "../paper/operations";
import type { Flags } from "./types";

export function modelReadiness(flags: Flags | null | undefined, now: number): string {
  if (!flags) return "Readiness unavailable";
  if (flags.model === "not_configured") return "Not configured";
  if (flags.model === "disconnected") return flags.model_error_class === "verification_expired" ? "Not recently checked" : "Disconnected";
  if (flags.model !== "connected") return "Readiness unavailable";
  const age = flags.model_last_verified_at ? now - Date.parse(flags.model_last_verified_at) : Number.NaN;
  return age >= 0 && age <= 15 * 60_000 ? "Connected" : "Not recently checked";
}

/** Provider readiness is separate from the recorded origin of each individual reply. */
export function ModelReadiness({ flags }: { flags: Flags | null | undefined }) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 15_000);
    return () => window.clearInterval(timer);
  }, []);
  return <p className="sx-note">
    Claude readiness: <strong>{modelReadiness(flags, now)}</strong>.
    {flags?.model_last_verified_at ? <> Last verified {dateLabel(flags.model_last_verified_at)}.</> : null}
    {flags?.model !== "connected" && flags?.model_error_class && flags.model_error_class !== "verification_expired" ? <> {readable(flags.model_error_class)}.</> : null}
  </p>;
}
