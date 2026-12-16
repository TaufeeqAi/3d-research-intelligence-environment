import { createContext, useContext, useEffect, useRef } from "react";

import type { DesktopBridge, DesktopEventName, DesktopEvents } from "./bridge";

/** The desktop bridge; null in the browser. Provided once, in Root. */
export const DesktopContext = createContext<DesktopBridge | null>(null);

/** The desktop bridge, or null when the app runs in a browser. */
export function useDesktop(): DesktopBridge | null {
  return useContext(DesktopContext);
}

/**
 * Listens to a desktop event while mounted. The handler may change between renders without
 * the listener being registered again.
 */
export function useDesktopEvent<E extends DesktopEventName>(
  event: E,
  handler: (payload: DesktopEvents[E]) => void,
) {
  const bridge = useDesktop();
  const latest = useRef(handler);
  useEffect(() => {
    latest.current = handler;
  });
  useEffect(() => {
    if (!bridge) return;
    let stop: (() => void) | null = null;
    let active = true;
    void bridge
      .on(event, (payload) => {
        if (active) latest.current(payload);
      })
      .then((unlisten) => {
        if (active) stop = unlisten;
        else unlisten();
      });
    return () => {
      active = false;
      stop?.();
    };
  }, [bridge, event]);
}
