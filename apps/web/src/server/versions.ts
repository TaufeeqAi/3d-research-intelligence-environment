/** API major versions this build of the web app can talk to (ADR-029). */
export const SUPPORTED_API_VERSIONS: readonly string[] = ["1"];

function parts(version: string): [number, number, number] | null {
  const match = /^\s*v?(\d+)\.(\d+)\.(\d+)/.exec(version);
  if (!match) return null;
  return [Number(match[1]), Number(match[2]), Number(match[3])];
}

/**
 * Compares two `major.minor.patch` versions: negative when `a` is older, zero when equal,
 * positive when newer. A pre-release suffix is ignored; an unreadable version counts as 0.0.0.
 */
export function compareVersions(a: string, b: string): number {
  const left = parts(a) ?? [0, 0, 0];
  const right = parts(b) ?? [0, 0, 0];
  for (let index = 0; index < 3; index += 1) {
    const difference = left[index]! - right[index]!;
    if (difference !== 0) return difference;
  }
  return 0;
}
