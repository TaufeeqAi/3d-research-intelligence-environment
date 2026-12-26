import { Button, Notice, Spinner } from "@research/ui";
import type { UseQueryResult } from "@tanstack/react-query";
import type { ReactNode } from "react";

import { ApiError, errorMessage } from "../lib/api";
import { waitBeforeRetry } from "../lib/waiting";

interface QueryStateProps<T> {
  query: UseQueryResult<T>;
  /** What is being loaded, for the loading message ("papers"). */
  what: string;
  children: (data: T) => ReactNode;
}

/** Loading and error states for one query, so every page reports them the same way. */
export function QueryState<T>({ query, what, children }: QueryStateProps<T>) {
  if (query.isPending) {
    return (
      <p
        className="m-0 flex items-center gap-2 py-6 text-[0.8125rem] text-fg-muted"
        aria-busy="true"
      >
        <Spinner />
        {waitBeforeRetry(query.failureReason) === null
          ? `Loading ${what}…`
          : `${errorMessage(query.failureReason)} This page tries again by itself.`}
      </p>
    );
  }
  if (query.isError) {
    return (
      <Notice
        tone="error"
        title={`The ${what} could not be loaded`}
        actions={
          <Button size="sm" onClick={() => void query.refetch()}>
            Try again
          </Button>
        }
      >
        {errorMessage(query.error)}
      </Notice>
    );
  }
  return <>{children(query.data)}</>;
}

/**
 * An error from a mutation, shown next to the action that failed. A refusal because the record
 * changed since it was read (409) says so and offers to load the current version.
 */
export function ActionError({ error, onReload }: { error: unknown; onReload?: () => void }) {
  if (!error) return null;
  if (error instanceof ApiError && error.status === 409 && onReload) {
    return (
      <Notice
        tone="warning"
        title="This record changed since you opened it"
        actions={
          <Button size="sm" onClick={onReload}>
            Load the current version
          </Button>
        }
      >
        {errorMessage(error)} Nothing was saved.
      </Notice>
    );
  }
  return <Notice tone="error">{errorMessage(error)}</Notice>;
}
