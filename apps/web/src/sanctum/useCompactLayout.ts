import { useEffect, useState } from "react";

export const COMPACT_QUERY = "(max-width: 1099px)";

export function isCompactLayout(): boolean {
  return typeof window.matchMedia === "function" && window.matchMedia(COMPACT_QUERY).matches;
}

/** Keep the accessible list layout in step with orientation changes and browser zoom. */
export function useCompactLayout(): boolean {
  const [compact, setCompact] = useState(isCompactLayout);
  useEffect(() => {
    const query = window.matchMedia(COMPACT_QUERY);
    const update = () => setCompact(query.matches);
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);
  return compact;
}
