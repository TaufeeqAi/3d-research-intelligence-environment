import type { LayoutResult } from "./common";
import { computeLayout } from "./index";
import type { LayoutJob, LayoutRequestMessage, LayoutResponseMessage } from "./protocol";

export interface LayoutOutcome {
  result: LayoutResult;
  durationMs: number;
  /** Where it ran: in a worker, or on the main thread when no worker could be started. */
  thread: "worker" | "main";
}

/** Rejects a job that a newer one replaced. Not an error worth reporting. */
export class LayoutCancelled extends Error {
  constructor() {
    super("layout replaced by a newer request");
    this.name = "LayoutCancelled";
  }
}

type WorkerFactory = () => Worker;

function defaultWorkerFactory(): WorkerFactory | null {
  if (typeof Worker === "undefined") return null;
  return () => new Worker(new URL("./layout.worker.ts", import.meta.url), { type: "module" });
}

interface Pending {
  id: number;
  job: LayoutJob;
  resolve: (outcome: LayoutOutcome) => void;
  reject: (error: Error) => void;
}

/**
 * Runs one layout at a time. A new request cancels the one in flight by terminating its worker:
 * a force simulation cannot be interrupted from outside, and waiting for a layout nobody will
 * see only delays the one that matters. Without workers (tests, or a policy that forbids them)
 * layouts run on the main thread, still asynchronously.
 */
export class LayoutRunner {
  private worker: Worker | null = null;
  private pending: Pending | null = null;
  private nextId = 1;
  private disposed = false;
  private factory: WorkerFactory | null;

  constructor(factory: WorkerFactory | null = defaultWorkerFactory()) {
    this.factory = factory;
  }

  run(job: LayoutJob): Promise<LayoutOutcome> {
    if (this.disposed) return Promise.reject(new LayoutCancelled());
    this.cancel();
    const id = this.nextId++;
    return new Promise<LayoutOutcome>((resolve, reject) => {
      this.pending = { id, job, resolve, reject };
      const worker = this.ensureWorker();
      if (worker) {
        const message: LayoutRequestMessage = { id, job };
        worker.postMessage(message);
      } else {
        this.runOnMainThread(id, job);
      }
    });
  }

  /** Abandons the job in flight, if any. */
  cancel() {
    if (!this.pending) return;
    const { reject } = this.pending;
    this.pending = null;
    if (this.worker) {
      this.worker.terminate();
      this.worker = null;
    }
    reject(new LayoutCancelled());
  }

  dispose() {
    this.cancel();
    this.disposed = true;
    this.worker?.terminate();
    this.worker = null;
  }

  private ensureWorker(): Worker | null {
    if (this.worker || !this.factory) return this.worker;
    try {
      const worker = this.factory();
      worker.onmessage = (event: MessageEvent<LayoutResponseMessage>) => this.receive(event.data);
      worker.onerror = (event) => {
        // A worker that cannot start (blocked by policy, failed to load) is not retried: the
        // main thread takes over for the rest of this runner's life.
        event.preventDefault();
        this.factory = null;
        this.worker?.terminate();
        this.worker = null;
        const pending = this.pending;
        if (pending) this.runOnMainThread(pending.id, pending.job);
      };
      this.worker = worker;
    } catch {
      this.factory = null;
      this.worker = null;
    }
    return this.worker;
  }

  private receive(message: LayoutResponseMessage) {
    const pending = this.pending;
    if (!pending || pending.id !== message.id) return;
    this.pending = null;
    if (message.ok) {
      pending.resolve({ result: message.result, durationMs: message.durationMs, thread: "worker" });
    } else {
      pending.reject(new Error(message.error));
    }
  }

  private runOnMainThread(id: number, job: LayoutJob) {
    // Yield first, so the frame that asked for the layout can still paint.
    setTimeout(() => {
      const pending = this.pending;
      if (!pending || pending.id !== id) return;
      const started = performance.now();
      try {
        const result = computeLayout(job.mode, job.graph, job.options);
        this.pending = null;
        pending.resolve({ result, durationMs: performance.now() - started, thread: "main" });
      } catch (error) {
        this.pending = null;
        pending.reject(error instanceof Error ? error : new Error(String(error)));
      }
    }, 0);
  }
}
