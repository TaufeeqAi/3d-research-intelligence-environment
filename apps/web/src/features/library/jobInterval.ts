/**
 * How often each unfinished paper is asked about, in milliseconds. Every two seconds for a few;
 * for a whole folder more slowly, so that all of them together stay at five requests a second.
 */
export function jobInterval(running: number): number {
  return Math.max(2000, running * 200);
}
