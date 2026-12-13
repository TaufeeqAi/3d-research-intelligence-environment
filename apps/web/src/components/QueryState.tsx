import { Notice } from "@research/ui";
import type { UseQueryResult } from "@tanstack/react-query";
import type { ReactNode } from "react";

import { errorMessage } from "../lib/api";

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

/** An error from a mutation, shown next to the action that failed. */
export function ActionError({ error }: { error: unknown }) {
  if (!error) return null;
  return <Notice tone="error">{errorMessage(error)}</Notice>;
}
