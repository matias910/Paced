import { useEffect, useRef } from "react";

/**
 * Triggers `onBoundary` when the user's local calendar date rolls over
 * (midnight boundary) or every 60 seconds when the tab is visible so overdue
 * status and Today highlights stay accurate without manual reloads.
 */
export function useTimeBoundaryRefresh(onBoundary, enabled = true) {
  const callbackRef = useRef(onBoundary);

  useEffect(() => {
    callbackRef.current = onBoundary;
  }, [onBoundary]);

  useEffect(() => {
    if (!enabled) return undefined;
    let lastMinuteKey = Math.floor(Date.now() / 60000);
    const id = window.setInterval(() => {
      if (document.visibilityState === "hidden") return;
      const nowMinute = Math.floor(Date.now() / 60000);
      if (nowMinute !== lastMinuteKey) {
        lastMinuteKey = nowMinute;
        callbackRef.current?.();
      }
    }, 60000);
    return () => window.clearInterval(id);
  }, [enabled]);
}
