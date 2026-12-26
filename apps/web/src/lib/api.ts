import type { Problem } from "@research/api-client";

/** A refused or failed API call, with the problem document the API answered with. */
export class ApiError extends Error {
  readonly status: number;
  readonly problem: Problem | null;
  /** Seconds the server asks to wait before the request is sent again, when it does. */
  readonly retryAfter: number | null;

  constructor(status: number, problem: Problem | null, retryAfter: number | null = null) {
    super(problem?.detail ?? `The request failed with status ${status}.`);
    this.name = "ApiError";
    this.status = status;
    this.problem = problem;
    this.retryAfter = retryAfter;
  }
}

/** The Retry-After header in seconds: a number, or a date when a proxy wrote it. */
export function retryAfterOf(response: Response): number | null {
  const value = response.headers.get("retry-after")?.trim();
  if (!value) return null;
  if (/^\d+$/.test(value)) return Number(value);
  const seconds = Math.ceil((Date.parse(value) - Date.now()) / 1000);
  return Number.isNaN(seconds) ? null : Math.max(seconds, 1);
}

function howLong(seconds: number | null): string {
  if (seconds === null) return "in a moment";
  if (seconds > 90) return `in ${Math.ceil(seconds / 60)} minutes`;
  return seconds === 1 ? "in 1 second" : `in ${seconds} seconds`;
}

function asProblem(error: unknown): Problem | null {
  if (
    typeof error === "object" &&
    error !== null &&
    "detail" in error &&
    typeof (error as { detail: unknown }).detail === "string"
  ) {
    return error as Problem;
  }
  return null;
}

interface Outcome<T> {
  data?: T;
  error?: unknown;
  response: Response;
}

/** The data of a successful call; anything else becomes an ApiError. */
export async function unwrap<T>(call: Promise<Outcome<T>>): Promise<T> {
  const { data, error, response } = await call;
  if (!response.ok) {
    throw new ApiError(response.status, asProblem(error), retryAfterOf(response));
  }
  return data as T;
}

/** A sentence for the person using the app. */
export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 401) return "Your session has ended. Sign in again.";
    if (error.status === 403) return `Not allowed: ${error.message}`;
    if (error.status === 422 && !error.problem) return "The request was not valid.";
    // From a proxy in front of the API. The API itself says which limit was reached.
    if (error.status === 429 && !error.problem) {
      return `Too many requests. Try again ${howLong(error.retryAfter)}.`;
    }
    return error.message;
  }
  if (error instanceof TypeError) return "The research API could not be reached.";
  return error instanceof Error ? error.message : "Something went wrong.";
}

export function isUnauthenticated(error: unknown): boolean {
  return error instanceof ApiError && error.status === 401;
}
