import { createContext, useContext } from "react";

import type { UpdateInfo, UpdateProgress } from "./bridge";

/** The desktop app's update state, shared by the update notice and the server screens. */
export interface Updates {
  /** A newer version the updater found, or null. */
  available: UpdateInfo | null;
  checking: boolean;
  installing: boolean;
  progress: UpdateProgress | null;
  /** Why the last install failed. */
  problem: string | null;
  /** Asks the update server; resolves to the update, or null when this is the latest. */
  check(): Promise<UpdateInfo | null>;
  /** Downloads, verifies and installs the update, then the app restarts. */
  install(): Promise<void>;
  dismiss(): void;
}

export const UpdatesContext = createContext<Updates | null>(null);

/** The update state; null in the browser. */
export function useUpdates(): Updates | null {
  return useContext(UpdatesContext);
}

/** "45%" or "12.3 MB" for a download in progress. */
export function progressText(progress: UpdateProgress | null): string {
  if (!progress) return "Starting the download…";
  if (progress.total && progress.total > 0) {
    return `Downloading… ${Math.min(100, Math.round((progress.downloaded / progress.total) * 100))}%`;
  }
  return `Downloading… ${(progress.downloaded / 1_000_000).toFixed(1)} MB`;
}
