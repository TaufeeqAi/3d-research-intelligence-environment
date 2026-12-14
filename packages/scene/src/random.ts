/**
 * Seeded randomness. Layouts and synthetic graphs must be reproducible: the same graph and seed
 * give the same picture on every machine, which keeps screenshots, tests and shared links stable.
 */

/** Mulberry32: tiny, fast and good enough for jitter and sampling (not for security). */
export function createRandom(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** FNV-1a: a stable 32-bit hash of a string, for per-node jitter that ignores input order. */
export function hashString(text: string): number {
  let hash = 0x811c9dc5;
  for (let i = 0; i < text.length; i += 1) {
    hash ^= text.charCodeAt(i);
    hash = Math.imul(hash, 0x01000193);
  }
  return hash >>> 0;
}

/** A number in [0, 1) derived from a string and a salt. */
export function unitHash(text: string, salt = 0): number {
  return hashString(`${salt}:${text}`) / 4294967296;
}
