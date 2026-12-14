/// <reference lib="webworker" />
/**
 * Computes layouts off the main thread: a force layout of thousands of nodes takes long enough
 * to drop frames, and the scene keeps animating while it runs.
 */
import { computeLayout } from "./index";
import type { LayoutRequestMessage, LayoutResponseMessage } from "./protocol";

const scope = self as unknown as DedicatedWorkerGlobalScope;

scope.onmessage = (event: MessageEvent<LayoutRequestMessage>) => {
  const { id, job } = event.data;
  const started = performance.now();
  let response: LayoutResponseMessage;
  try {
    const result = computeLayout(job.mode, job.graph, job.options);
    response = { id, ok: true, result, durationMs: performance.now() - started };
    scope.postMessage(response, [result.positions.buffer]);
  } catch (error) {
    response = { id, ok: false, error: error instanceof Error ? error.message : String(error) };
    scope.postMessage(response);
  }
};
