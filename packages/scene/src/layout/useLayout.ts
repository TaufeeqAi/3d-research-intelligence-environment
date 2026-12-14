import { useEffect, useRef, useState } from "react";

import type { SceneLayoutState } from "../types";
import type { LayoutJob } from "./protocol";
import { LayoutCancelled, LayoutRunner, type LayoutOutcome } from "./runner";

export interface LayoutStatus {
  /** The latest finished layout and the job it answers; may belong to an older job. */
  settled: { job: LayoutJob; outcome: LayoutOutcome } | null;
  state: SceneLayoutState;
  error: string | null;
}

/**
 * Computes `job` off the main thread and keeps the last finished layout. Until a new job
 * finishes, the previous layout stays on screen, so the scene never blanks while it works.
 * The caller must keep `job` referentially stable (memoise it) or every render relayouts.
 */
export function useLayout(job: LayoutJob | null): LayoutStatus {
  const runnerRef = useRef<LayoutRunner | null>(null);
  const [settled, setSettled] = useState<LayoutStatus["settled"]>(null);
  const [failure, setFailure] = useState<{ job: LayoutJob; error: string } | null>(null);

  useEffect(() => {
    const runner = new LayoutRunner();
    runnerRef.current = runner;
    return () => {
      runner.dispose();
      runnerRef.current = null;
    };
  }, []);

  useEffect(() => {
    const runner = runnerRef.current;
    if (!job || !runner) return;
    let live = true;
    runner.run(job).then(
      (outcome) => {
        if (live) setSettled({ job, outcome });
      },
      (error: unknown) => {
        if (!live || error instanceof LayoutCancelled) return;
        setFailure({ job, error: error instanceof Error ? error.message : String(error) });
      },
    );
    return () => {
      live = false;
    };
  }, [job]);

  const done = settled?.job === job || failure?.job === job;
  return {
    settled,
    state: job && !done ? "computing" : "ready",
    error: failure?.job === job ? failure.error : null,
  };
}
