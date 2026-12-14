import type { ReviewStatus } from "@research/api-client";
import { ChevronRight, CircleDashed } from "lucide-react";
import type { ReactNode } from "react";

import { isAccepted } from "../lib/format";

interface ReviewGroupsProps<T> {
  items: readonly T[];
  status: (item: T) => ReviewStatus;
  render: (item: T) => ReactNode;
  /** Plural noun for the items ("claims"). */
  noun: string;
  /** A link to where the waiting items are reviewed. */
  reviewLink?: ReactNode;
}

const list = "m-0 grid list-none gap-2 p-0";

/**
 * Accepted items first. Items nobody has accepted yet are kept apart in a labelled tray and
 * rejected ones are folded away, so an unverified item is never read as an accepted one
 * (product requirements, A6).
 */
export function ReviewGroups<T>({ items, status, render, noun, reviewLink }: ReviewGroupsProps<T>) {
  const accepted = items.filter((item) => isAccepted(status(item)));
  const waiting = items.filter((item) => ["proposed", "disputed"].includes(status(item)));
  const rejected = items.filter((item) => status(item) === "rejected");

  return (
    <div className="grid gap-4">
      {accepted.length > 0 ? (
        <ul className={list}>{accepted.map(render)}</ul>
      ) : (
        <p className="m-0 text-[0.8125rem] text-fg-muted">No accepted {noun} yet.</p>
      )}
      {waiting.length > 0 ? (
        <section
          aria-label={`Unverified ${noun}`}
          className="rounded-xl border border-dashed border-warning/50 bg-warning-soft p-4"
        >
          <h3 className="m-0 flex items-center gap-2 text-[0.8125rem] font-semibold text-fg">
            <CircleDashed aria-hidden="true" className="size-4 text-warning" />
            Unverified: waiting for review ({waiting.length})
          </h3>
          <p className="m-0 mt-1 mb-3 text-[0.8125rem] text-fg-muted">
            Extracted but not accepted. Not used as established findings until a person or the
            checks accept them. {reviewLink}
          </p>
          <ul className={list}>{waiting.map(render)}</ul>
        </section>
      ) : null}
      {rejected.length > 0 ? (
        <details className="group rounded-xl border border-border bg-surface-2/50 px-4 py-3">
          <summary className="flex list-none items-center gap-2 text-[0.8125rem] font-medium text-fg-muted marker:hidden [&::-webkit-details-marker]:hidden">
            <ChevronRight
              aria-hidden="true"
              className="size-4 transition-transform group-open:rotate-90"
            />
            Rejected {noun} ({rejected.length})
          </summary>
          <ul className={`${list} mt-3`}>{rejected.map(render)}</ul>
        </details>
      ) : null}
    </div>
  );
}
