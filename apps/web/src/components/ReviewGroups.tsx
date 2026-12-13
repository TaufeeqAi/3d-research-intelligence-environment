import type { ReviewStatus } from "@research/api-client";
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
    <div className="review-groups">
      {accepted.length > 0 ? (
        <ul className="item-list">{accepted.map(render)}</ul>
      ) : (
        <p className="muted">No accepted {noun} yet.</p>
      )}
      {waiting.length > 0 ? (
        <section className="tray" aria-label={`Unverified ${noun}`}>
          <h3 className="tray__title">Unverified: waiting for review ({waiting.length})</h3>
          <p className="tray__text">
            Extracted but not accepted. Not used as established findings until a person or the
            checks accept them. {reviewLink}
          </p>
          <ul className="item-list">{waiting.map(render)}</ul>
        </section>
      ) : null}
      {rejected.length > 0 ? (
        <details className="rejected">
          <summary>
            Rejected {noun} ({rejected.length})
          </summary>
          <ul className="item-list">{rejected.map(render)}</ul>
        </details>
      ) : null}
    </div>
  );
}
