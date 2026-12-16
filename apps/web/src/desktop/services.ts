import type { IngestionState } from "@research/api-client";
import { createContext, useContext } from "react";

import { INGESTION_STATE } from "../lib/format";
import { safeNext } from "../session";
import type { PickedFile } from "./bridge";

/** The key under which the last page shown for a server is remembered. */
export function lastRouteKey(origin: string): string {
  return `ri.lastRoute:${origin}`;
}

/** Pages worth reopening at start: pages of this app, not sign-in or the test benches. */
export function restorable(path: string | null): path is string {
  return (
    !!path &&
    safeNext(path, "") === path &&
    !/^\/sign-in(?:[/?#]|$)/.test(path) &&
    !path.startsWith("/auth/") &&
    !path.startsWith("/lab/")
  );
}

// ------------------------------------------------------------------ import queue

/**
 * Files chosen from the menu or dropped on the window, waiting for a workspace's upload panel
 * to send them. They go through the same upload as files chosen on the Library page.
 */
export interface ImportQueue {
  add(workspaceId: string, files: PickedFile[]): void;
  /** Removes and returns the files waiting for a workspace. */
  take(workspaceId: string): PickedFile[];
  /**
   * Calls the listener whenever files wait for the workspace, including right away when some
   * already do. Calls are asynchronous, never during the caller's render or effect.
   */
  watch(workspaceId: string, listener: () => void): () => void;
  /** Removes and returns every waiting file, for every workspace. */
  clear(): PickedFile[];
}

export function createImportQueue(): ImportQueue {
  const waiting = new Map<string, PickedFile[]>();
  const listeners = new Map<string, Set<() => void>>();

  function announce(workspaceId: string) {
    for (const listener of listeners.get(workspaceId) ?? []) queueMicrotask(listener);
  }

  return {
    add(workspaceId, files) {
      if (files.length === 0) return;
      waiting.set(workspaceId, [...(waiting.get(workspaceId) ?? []), ...files]);
      announce(workspaceId);
    },
    take(workspaceId) {
      const files = waiting.get(workspaceId) ?? [];
      waiting.delete(workspaceId);
      return files;
    },
    watch(workspaceId, listener) {
      const set = listeners.get(workspaceId) ?? new Set();
      set.add(listener);
      listeners.set(workspaceId, set);
      if (waiting.get(workspaceId)?.length) queueMicrotask(listener);
      return () => {
        set.delete(listener);
      };
    },
    clear() {
      const files = [...waiting.values()].flat();
      waiting.clear();
      return files;
    },
  };
}

export const ImportQueueContext = createContext<ImportQueue | null>(null);

/** The desktop import queue; null in the browser. */
export function useImportQueue(): ImportQueue | null {
  return useContext(ImportQueueContext);
}

/**
 * Whether a signed-in workspace is there to take dropped files. When none is (the Connect
 * page, a server that cannot be reached, start-up), the app shell discards the handles of
 * dropped files instead.
 */
export interface DropTarget {
  /** Marks a workspace as ready; returns the function that unmarks it. */
  attach(): () => void;
  attached(): boolean;
}

export function createDropTarget(): DropTarget {
  let count = 0;
  return {
    attach() {
      count += 1;
      let done = false;
      return () => {
        if (done) return;
        done = true;
        count -= 1;
      };
    },
    attached: () => count > 0,
  };
}

export const DropTargetContext = createContext<DropTarget | null>(null);

export function useDropTarget(): DropTarget | null {
  return useContext(DropTargetContext);
}

// ------------------------------------------------------------------ notifications

export interface ActivityNotification {
  title: string;
  body: string;
}

const INGESTION_STATES = new Set<string>(Object.keys(INGESTION_STATE));
const RUN_STATUSES = new Set(["running", "succeeded", "failed", "cancelled"]);
const JOB_FINAL = new Set<string>(["COMPLETED", "FAILED", "CANCELLED", "NEEDS_REVIEW"]);
const RUN_FINAL = new Set(["succeeded", "failed", "cancelled"]);
/** Enough to follow every job and run a person can have open; the oldest are forgotten. */
const MEMORY = 2000;

interface Job {
  kind: "job";
  id: string;
  state: IngestionState;
  failed_stage: IngestionState | null;
}

interface Run {
  kind: "run";
  id: string;
  status: string;
  question: string;
}

/** The ingestion jobs and research runs in a query's data, one or a list of them. */
function trackedItems(data: unknown): (Job | Run)[] {
  const items =
    typeof data === "object" && data !== null && Array.isArray((data as { items?: unknown }).items)
      ? (data as { items: unknown[] }).items
      : [data];
  const found: (Job | Run)[] = [];
  for (const item of items) {
    if (typeof item !== "object" || item === null) continue;
    const record = item as Record<string, unknown>;
    if (typeof record.id !== "string") continue;
    if (
      typeof record.state === "string" &&
      INGESTION_STATES.has(record.state) &&
      "paper_version_id" in record
    ) {
      found.push({
        kind: "job",
        id: record.id,
        state: record.state as IngestionState,
        failed_stage: (record.failed_stage as IngestionState | null | undefined) ?? null,
      });
    } else if (
      typeof record.status === "string" &&
      RUN_STATUSES.has(record.status) &&
      typeof record.question === "string"
    ) {
      found.push({ kind: "run", id: record.id, status: record.status, question: record.question });
    }
  }
  return found;
}

function remember(map: Map<string, string>, key: string, value: string) {
  map.delete(key);
  map.set(key, value);
  if (map.size > MEMORY) map.delete(map.keys().next().value as string);
}

/**
 * Tells the person, through a desktop notification, when an ingestion job or research run the
 * app is following finishes. Only a change seen happening counts: a job already finished when
 * it first appears says nothing, and each finish is told once.
 */
export class ActivityNotifier {
  private readonly seen = new Map<string, string>();
  private readonly names = new Map<string, string>();

  constructor(private readonly send: (notification: ActivityNotification) => void) {}

  /** The file name to use for a job the app uploaded itself. */
  rememberJobName(jobId: string, name: string) {
    remember(this.names, jobId, name);
  }

  /** Looks at fresh query data for jobs and runs that just finished. */
  observe(queryKey: readonly unknown[], data: unknown) {
    if (queryKey[0] !== "w" || data === undefined) return;
    for (const item of trackedItems(data)) {
      const now = item.kind === "job" ? item.state : item.status;
      const key = `${item.kind}:${item.id}`;
      const before = this.seen.get(key);
      remember(this.seen, key, now);
      const finals = item.kind === "job" ? JOB_FINAL : RUN_FINAL;
      if (before === undefined || finals.has(before) || !finals.has(now)) continue;
      const notification = item.kind === "job" ? this.jobText(item) : runText(item);
      if (notification) this.send(notification);
    }
  }

  /** A run followed outside the query cache (a streamed answer) has finished. */
  runFinished(run: { id: string; status: string; question: string }) {
    const key = `run:${run.id}`;
    if (RUN_FINAL.has(this.seen.get(key) ?? "")) return;
    remember(this.seen, key, run.status);
    const notification = runText({ kind: "run", ...run });
    if (notification) this.send(notification);
  }

  private jobText(job: Job): ActivityNotification | null {
    const name = this.names.get(job.id) ?? "A paper";
    switch (job.state) {
      case "COMPLETED":
        return { title: "Paper ready", body: `${name} was processed and is in the library.` };
      case "NEEDS_REVIEW":
        return {
          title: "Paper needs review",
          body: `${name} was processed; part of it needs a person to check.`,
        };
      case "FAILED": {
        const stage = job.failed_stage ? INGESTION_STATE[job.failed_stage]?.label : null;
        return {
          title: "Paper could not be processed",
          body: `${name} failed${stage ? ` at “${stage}”` : ""}.`,
        };
      }
      default:
        return null;
    }
  }
}

function runText(run: Run): ActivityNotification | null {
  if (run.status === "succeeded") return { title: "Answer ready", body: run.question };
  if (run.status === "failed") return { title: "Research run failed", body: run.question };
  return null;
}

/** Cuts text to a length, ending with an ellipsis when it was cut. */
export function clip(text: string, limit: number): string {
  const flat = text.replace(/\s+/g, " ").trim();
  return flat.length <= limit ? flat : `${flat.slice(0, limit - 1).trimEnd()}…`;
}

export const NotifierContext = createContext<ActivityNotifier | null>(null);

/** The desktop activity notifier; null in the browser. */
export function useNotifier(): ActivityNotifier | null {
  return useContext(NotifierContext);
}
