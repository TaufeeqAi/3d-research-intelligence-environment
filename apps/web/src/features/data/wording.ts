import type { DeletionPreview } from "@research/api-client";

import { formatRelative, plural } from "../../lib/format";

type Group = keyof DeletionPreview["removed"];

/** The kinds of records a person knows, in the order the dialog lists them. */
const GROUPS: readonly [Group, string, string][] = [
  ["projects", "project", "projects"],
  ["papers", "paper", "papers"],
  ["files", "original file", "original files"],
  ["evidence", "evidence passage", "evidence passages"],
  ["claims", "claim", "claims"],
  ["results", "reported result", "reported results"],
  ["entities", "entity", "entities"],
  ["relationships", "relationship", "relationships"],
  ["conflicts", "conflict assessment", "conflict assessments"],
  ["hypotheses", "hypothesis or experiment proposal", "hypotheses and experiment proposals"],
  ["reviews", "review decision", "review decisions"],
  ["annotations", "note", "notes"],
  ["answers", "saved answer", "saved answers"],
  ["searches", "search", "searches"],
  ["exports", "export", "exports"],
  ["people", "person", "people"],
  // Links, versions and index entries: named last, because nobody ever created one by hand.
  ["supporting", "supporting record", "supporting records"],
];

/** "2 papers", "1 hypothesis …": one line per kind of record that occurs. */
export function countLines(counts: DeletionPreview["removed"]): string[] {
  return GROUPS.flatMap(([group, one, many]) => {
    const count = counts[group] ?? 0;
    return count > 0 ? [plural(count, one, many)] : [];
  });
}

/** "7 days", "36 hours", "10 minutes"; null when there is no grace period. */
export function graceText(seconds: number): string | null {
  if (seconds <= 0) return null;
  const units: [number, string][] = [
    [86_400, "day"],
    [3_600, "hour"],
    [60, "minute"],
  ];
  for (const [size, unit] of units) {
    if (seconds >= size && seconds % size === 0) return plural(seconds / size, unit);
  }
  return plural(Math.max(1, Math.round(seconds / 60)), "minute");
}

/** What the notice of a waiting deletion says first. A worker may begin a little late. */
export function pendingTitle(what: string, executeAfter: string, now: Date = new Date()): string {
  return new Date(executeAfter) <= now
    ? `This ${what} is about to be deleted`
    : `This ${what} will be deleted ${formatRelative(executeAfter, now)}`;
}

/** 1234567 → "1.2 MB". */
export function sizeText(bytes: number | null): string {
  if (bytes === null) return "";
  const units = ["B", "KB", "MB", "GB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1000 && unit < units.length - 1) {
    value /= 1000;
    unit += 1;
  }
  return `${unit === 0 || value >= 100 ? Math.round(value) : value.toFixed(1)} ${units[unit]}`;
}
