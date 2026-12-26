import type { ApiToken, Permission } from "@research/api-client";
import type { StatusTone } from "@research/ui";

export interface TokenScope {
  permission: Permission;
  label: string;
  /** What a program can do with it, for somebody who does not know the roles. */
  detail: string;
}

/** What a token can be allowed to do. The server refuses everything else for a token. */
export const TOKEN_SCOPES: readonly TokenScope[] = [
  {
    permission: "read",
    label: "Read",
    detail:
      "See papers, evidence, claims, conflicts and the knowledge graph. Search, ask questions and look for gaps.",
  },
  {
    permission: "write_library",
    label: "Add papers",
    detail: "Upload papers, correct their details, and start or repeat their processing.",
  },
  {
    permission: "write_claims",
    label: "Write claims",
    detail: "Add claims, notes, conflicts and hypotheses. They still wait for a person's review.",
  },
  {
    permission: "manage_projects",
    label: "Manage projects",
    detail: "Create projects and choose which papers belong to them.",
  },
];

/** The scopes of a token in the order the choice shows them. */
export function scopeLabels(token: ApiToken): string[] {
  const known = TOKEN_SCOPES.filter((scope) => token.scopes.includes(scope.permission));
  return known.map((scope) => scope.label);
}

export const TOKEN_STATE: Record<ApiToken["state"], { label: string; tone: StatusTone }> = {
  active: { label: "Active", tone: "ok" },
  expired: { label: "Expired", tone: "pending" },
  revoked: { label: "Revoked", tone: "error" },
};

const LIFETIMES = [7, 30, 60, 90, 180, 365];
const USUAL_LIFETIME = 30;

/** The lifetimes to choose from, up to the longest this server allows. */
export function lifetimes(maxDays: number): number[] {
  return [...new Set([...LIFETIMES.filter((days) => days < maxDays), maxDays])];
}

export function usualLifetime(maxDays: number): number {
  return Math.min(USUAL_LIFETIME, maxDays);
}

/** A day without its time: "24 Jan 2027". */
export function formatDay(value: string | Date): string {
  const date = typeof value === "string" ? new Date(value) : value;
  return date.toLocaleDateString(undefined, { dateStyle: "medium" });
}

/** The day this many days from now. */
export function dayAfter(days: number, now: Date = new Date()): string {
  return formatDay(new Date(now.getTime() + days * 24 * 3600 * 1000));
}

/** Whether the secret from before the last rotation still works. */
export function previousStillWorks(token: ApiToken, now: Date = new Date()): boolean {
  return (
    token.state === "active" &&
    token.previous_valid_until !== null &&
    new Date(token.previous_valid_until) > now
  );
}

/** How long the old token keeps working after a rotation, in hours. */
export const OVERLAPS: readonly { hours: number; label: string }[] = [
  { hours: 0, label: "Stops at once" },
  { hours: 1, label: "Works for 1 more hour" },
  { hours: 24, label: "Works for 1 more day" },
  { hours: 168, label: "Works for 7 more days" },
];
