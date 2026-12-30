import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, call } from "./api";

/** Loads a path, again every `seconds` while the tab is visible, and when asked to.
 *  While reloading, the last answer stays on screen. */
export function useApi<T>(path: string | null, seconds?: number | ((data: T) => number)) {
  const [state, setState] = useState<{ path: string | null; data?: T; error?: string }>({ path });
  const wanted = useRef(path);
  wanted.current = path;

  const reload = useCallback(async () => {
    if (path === null) return;
    try {
      const data = await call<T>("GET", path);
      if (wanted.current === path) setState({ path, data });
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      if (wanted.current === path)
        setState((old) => ({ path, data: old.path === path ? old.data : undefined, error: error.message }));
    }
  }, [path]);

  useEffect(() => void reload(), [reload]);

  const current = state.path === path ? state : { path };
  const data = current.data;
  const wait = typeof seconds === "function" ? data && seconds(data) : seconds;
  useEffect(() => {
    if (!wait) return;
    const timer = setInterval(() => {
      if (document.visibilityState === "visible") void reload();
    }, wait * 1000);
    return () => clearInterval(timer);
  }, [wait, reload]);

  const set = useCallback((next: T) => setState({ path, data: next }), [path]);
  return { data, error: current.error, reload, set };
}

/** Runs one action at a time and keeps the sentence of a refusal. */
export function useAction() {
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const run = useCallback(async (name: string, work: () => Promise<void>) => {
    setBusy(name);
    setError(null);
    try {
      await work();
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : String(problem));
    } finally {
      setBusy(null);
    }
  }, []);
  return { busy, error, run };
}
