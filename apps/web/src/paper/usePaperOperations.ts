import { useCallback, useEffect, useRef, useState } from "react";
import { apiGet, apiPost } from "../api/client";
import { isPaperOperations, snapshotCurrent, type PaperControlResult, type PaperOperations } from "./operations";

export const PAPER_OPERATIONS_PATH = "/api/v1/paper/operations";
const POLL_MS = 30_000;
const DEADLINE_MS = 10_000;

export type PaperOperationsModel = {
  data: PaperOperations | null;
  status: "loading" | "ready" | "stale" | "error";
  refreshing: boolean;
  controlPending: boolean;
  controlNote: string | null;
  now: number;
  refresh: () => void;
  setPaused: (paused: boolean) => Promise<void>;
};

export function usePaperOperations(enabled = true): PaperOperationsModel {
  const [data, setData] = useState<PaperOperations | null>(null);
  const [status, setStatus] = useState<PaperOperationsModel["status"]>("loading");
  const [refreshing, setRefreshing] = useState(false);
  const [controlPending, setControlPending] = useState(false);
  const [controlNote, setControlNote] = useState<string | null>(null);
  const [now, setNow] = useState(Date.now);
  const latest = useRef<PaperOperations | null>(null);
  const mounted = useRef(false);
  const generation = useRef(0);
  const reading = useRef<AbortController | null>(null);
  const readTimer = useRef<number | null>(null);
  const writing = useRef<AbortController | null>(null);

  const cancelRead = useCallback(() => {
    generation.current += 1;
    reading.current?.abort();
    reading.current = null;
    if (readTimer.current !== null) window.clearTimeout(readTimer.current);
    readTimer.current = null;
  }, []);

  const refresh = useCallback(() => {
    if (!mounted.current || writing.current) return;
    cancelRead();
    const ticket = generation.current;
    const controller = new AbortController();
    reading.current = controller;
    const current = () => mounted.current && ticket === generation.current && !controller.signal.aborted;
    const fail = () => {
      if (!current()) return;
      setStatus(latest.current ? "stale" : "error");
      setRefreshing(false);
      setNow(Date.now());
    };
    setRefreshing(true);
    setNow(Date.now());
    readTimer.current = window.setTimeout(() => {
      fail();
      controller.abort();
    }, DEADLINE_MS);
    void apiGet<unknown>(PAPER_OPERATIONS_PATH, { signal: controller.signal })
      .then((payload) => {
        if (!current()) return;
        if (!isPaperOperations(payload)) { fail(); return; }
        latest.current = payload;
        setData(payload);
        setStatus("ready");
        setNow(Date.now());
      })
      .catch(fail)
      .finally(() => {
        if (ticket !== generation.current) return;
        if (readTimer.current !== null) window.clearTimeout(readTimer.current);
        readTimer.current = null;
        reading.current = null;
        if (mounted.current) setRefreshing(false);
      });
  }, [cancelRead]);

  useEffect(() => {
    if (!enabled) return;
    mounted.current = true;
    refresh();
    const visibleRefresh = () => { if (document.visibilityState !== "hidden") refresh(); };
    const poll = window.setInterval(visibleRefresh, POLL_MS);
    const clock = window.setInterval(() => setNow(Date.now()), 15_000);
    window.addEventListener("focus", visibleRefresh);
    document.addEventListener("visibilitychange", visibleRefresh);
    return () => {
      mounted.current = false;
      cancelRead();
      writing.current?.abort();
      window.clearInterval(poll);
      window.clearInterval(clock);
      window.removeEventListener("focus", visibleRefresh);
      document.removeEventListener("visibilitychange", visibleRefresh);
    };
  }, [cancelRead, refresh, enabled]);

  const setPaused = useCallback(async (paused: boolean) => {
    if (!mounted.current || writing.current || !latest.current?.enabled || !latest.current.account
      || !snapshotCurrent(latest.current, status, Date.now())) return;
    cancelRead();
    setRefreshing(false);
    const controller = new AbortController();
    writing.current = controller;
    setControlPending(true);
    setControlNote(null);
    let timeout = 0;
    try {
      const deadline = new Promise<never>((_resolve, reject) => {
        controller.signal.addEventListener("abort", () => reject(new Error("unconfirmed")), { once: true });
        timeout = window.setTimeout(() => controller.abort(), DEADLINE_MS);
      });
      const result = await Promise.race([
        apiPost<PaperControlResult>("/api/v1/paper/control", { paused }, { signal: controller.signal }),
        deadline,
      ]);
      if (!mounted.current || controller.signal.aborted) return;
      if (result?.mode !== "internal_paper" || result.live_execution !== false || result.paused !== paused) throw new Error("unconfirmed");
      if (latest.current?.account) {
        const next = { ...latest.current, account: { ...latest.current.account, paused: result.paused } };
        latest.current = next;
        setData(next);
      }
      setControlNote(paused ? "Simulated account paused." : "Simulated account resumed.");
    } catch {
      if (mounted.current) {
        setStatus(latest.current ? "stale" : "error");
        setControlNote("The account change could not be confirmed. Check the refreshed status before trying again.");
      }
    } finally {
      window.clearTimeout(timeout);
      writing.current = null;
      if (mounted.current) {
        setControlPending(false);
        refresh();
      }
    }
  }, [cancelRead, refresh, status]);

  return { data, status, refreshing, controlPending, controlNote, now, refresh, setPaused };
}
