import { ApiError } from "./api";

/**
 * How the app behaves when the server asks it to wait (429, or 503 with a Retry-After): it
 * waits as long as it was told and tries again a few times by itself. Nothing else is sent in
 * the meantime for the same thing, so many open tabs cannot turn one refusal into a flood.
 */

/** Longer than this, the person decides: nobody watches a spinner for minutes. */
const LONGEST_WAIT_SECONDS = 60;
/** How often a page that loads something waits before it says so. */
const PATIENT_TRIES = 3;

/** Seconds to wait before the same request may be sent again; null when it should not be. */
export function waitBeforeRetry(error: unknown): number | null {
  if (!(error instanceof ApiError) || error.retryAfter === null) return null;
  return error.retryAfter <= LONGEST_WAIT_SECONDS ? error.retryAfter : null;
}

/** TanStack Query's `retry`: `failures` counts the ones before this. */
export function retryQuery(failures: number, error: unknown): boolean {
  if (waitBeforeRetry(error) !== null) return failures < PATIENT_TRIES;
  // The server understood the request and refused it. Asking again gives the same answer.
  if (error instanceof ApiError && error.status < 500) return false;
  return failures < 1;
}

/** TanStack Query's `retryDelay`, in milliseconds. */
export function retryQueryDelay(failures: number, error: unknown): number {
  const wait = waitBeforeRetry(error);
  // Up to a second more: tabs that were refused together do not come back together.
  if (wait !== null) return wait * 1000 + Math.random() * 1000;
  return Math.min(1000 * 2 ** failures, 30_000);
}

/** Resolves after `seconds`, or at once when `signal` is aborted. */
export function pause(seconds: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    if (signal.aborted) return resolve();
    const done = () => {
      clearTimeout(timer);
      signal.removeEventListener("abort", done);
      resolve();
    };
    const timer = setTimeout(done, seconds * 1000);
    signal.addEventListener("abort", done);
  });
}
