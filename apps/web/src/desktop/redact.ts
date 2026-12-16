/**
 * Removes what must never reach the desktop app's log from an error message: tokens,
 * authorization codes, e-mail addresses. Then shortens it (ADR-029, logs are redacted).
 */
const MAX_LENGTH = 500;

export function redact(message: string): string {
  return message
    .replace(/Bearer\s+[\w.~+/-]+=*/gi, "Bearer [redacted]")
    .replace(/eyJ[\w-]*\.[\w-]+\.[\w-]*/g, "[token]")
    .replace(
      /([?&#](?:code|state|access_token|refresh_token|id_token|session_state)=)[^&#\s]*/gi,
      "$1[redacted]",
    )
    .replace(/[\w.+-]+@[\w-]+(?:\.[\w-]+)+/g, "[email]")
    .slice(0, MAX_LENGTH);
}

/** A line describing a thrown value, without its stack. */
export function describeError(value: unknown): string {
  if (value instanceof Error) return `${value.name}: ${value.message}`;
  if (typeof value === "string") return value;
  try {
    return JSON.stringify(value) ?? String(value);
  } catch {
    return String(value);
  }
}

/** Allows at most `limit` calls per `windowMs`, so an error loop cannot flood the log. */
export function rateLimiter(limit: number, windowMs: number, now = () => Date.now()) {
  const times: number[] = [];
  return (): boolean => {
    const current = now();
    while (times.length > 0 && current - times[0]! >= windowMs) times.shift();
    if (times.length >= limit) return false;
    times.push(current);
    return true;
  };
}
