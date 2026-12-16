import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type ReactNode } from "react";

import { useSession } from "../session";
import type { DesktopBridge } from "./bridge";
import { useDesktop } from "./context";
import {
  ActivityNotifier,
  clip,
  createImportQueue,
  ImportQueueContext,
  NotifierContext,
} from "./services";

/**
 * The desktop app's import queue and activity notifier, for every page below. The notifier
 * follows the query cache, so any page that shows a job or a run feeds it. In the browser it
 * renders its children only.
 */
export function DesktopServices({ children }: { children: ReactNode }) {
  const bridge = useDesktop();
  if (!bridge) return <>{children}</>;
  return <DesktopServicesIn bridge={bridge}>{children}</DesktopServicesIn>;
}

function DesktopServicesIn({ bridge, children }: { bridge: DesktopBridge; children: ReactNode }) {
  const queryClient = useQueryClient();
  const { subject } = useSession();
  const [queue] = useState(createImportQueue);
  // Files queued for one person are never uploaded for the next: when the identity changes
  // (sign-out, a refused session, another server), the queue is emptied and its handles given
  // back.
  useEffect(
    () => () => {
      const files = queue.clear();
      if (files.length > 0) {
        void bridge.importDiscard(files.map((file) => file.token)).catch(() => undefined);
      }
    },
    [bridge, queue, subject],
  );
  const [notifier] = useState(
    () =>
      new ActivityNotifier(({ title, body }) => {
        // Rust shows it only while the window is in the background.
        void bridge.notify(clip(title, 80), clip(body, 240)).catch(() => undefined);
      }),
  );

  useEffect(
    () =>
      queryClient.getQueryCache().subscribe((event) => {
        if (
          event.type === "added" ||
          (event.type === "updated" && event.action.type === "success")
        ) {
          notifier.observe(event.query.queryKey, event.query.state.data);
        }
      }),
    [notifier, queryClient],
  );

  return (
    <ImportQueueContext.Provider value={queue}>
      <NotifierContext.Provider value={notifier}>{children}</NotifierContext.Provider>
    </ImportQueueContext.Provider>
  );
}
