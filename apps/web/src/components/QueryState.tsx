import { Notice } from "@research/ui";
import type { UseQueryResult } from "@tanstack/react-query";
import type { ReactNode } from "react";

import { ApiError, errorMessage } from "../lib/api";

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
      <p className="loading" aria-busy="true">
        Loading {what}…
      </p>
    );
  }
  if (query.isError) {
    return (
      <Notice
        tone="error"
        title={`The ${what} could not be loaded`}
        actions={
          <button type="button" onClick={() => void query.refetch()}>
            Try again
          </button>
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
          <button type="button" onClick={onReload}>
            Load the current version
          </button>
        }
      >
        {errorMessage(error)} Nothing was saved.
      </Notice>
    );
  }
  return <Notice tone="error">{errorMessage(error)}</Notice>;
}
