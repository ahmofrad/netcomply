"use client";

import { useCallback, useEffect, useRef } from "react";

/**
 * Run `load` on an interval until `stopWhen` says the data is settled.
 * Pauses while the tab is hidden, and always loads once on mount / when the
 * key changes. A failed load keeps the previous data and retries next tick.
 */
export function usePolling(
  key: string,
  load: () => Promise<boolean>,
  intervalMs = 15000
) {
  const loadRef = useRef(load);
  loadRef.current = load;

  const run = useCallback(async () => {
    let done = false;
    try {
      done = await loadRef.current();
    } catch {
      done = false;
    }
    return done;
  }, []);

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | null = null;

    async function cycle() {
      const done = await run();
      if (cancelled || done) return;
      timer = setTimeout(() => {
        if (document.visibilityState === "hidden") {
          // Wait for the tab to become visible again instead of polling away.
          const onVisible = () => {
            if (document.visibilityState === "visible") {
              document.removeEventListener("visibilitychange", onVisible);
              void cycle();
            }
          };
          document.addEventListener("visibilitychange", onVisible);
          return;
        }
        void cycle();
      }, intervalMs);
    }

    void cycle();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [key, run, intervalMs]);
}
