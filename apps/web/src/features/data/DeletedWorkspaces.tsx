import type { Deletion } from "@research/api-client";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  StatusBadge,
} from "@research/ui";
import { useId } from "react";

import { formatCount, formatDate } from "../../lib/format";
import { useMe } from "../../lib/hooks";
import { useOrganizationDeletions } from "./hooks";

const SHOWN = 5;

/** Workspace deletions that began: once the workspace is gone, no page of it can say so. */
function begun(items: readonly Deletion[]): Deletion[] {
  return items.filter(
    (item) => item.kind === "workspace" && (item.state === "running" || item.state === "completed"),
  );
}

/** The end of workspace deletions, for the administrators who asked for them. */
export function DeletedWorkspaces() {
  const heading = useId();
  const me = useMe();
  const administers =
    me.data?.roles.some((role) => role.permissions.includes("export_and_delete_workspaces")) ??
    false;
  const deletions = useOrganizationDeletions(administers);
  const items = begun(deletions.data?.items ?? []).slice(0, SHOWN);
  if (items.length === 0) return null;
  return (
    <section aria-labelledby={heading}>
      <Card>
        <CardHeader>
          <div>
            <CardTitle id={heading}>Deleted workspaces</CardTitle>
            <CardDescription>
              Only the record that they were deleted is kept: no names and no content.
            </CardDescription>
          </div>
        </CardHeader>
        <CardContent>
          <ul className="m-0 list-none divide-y divide-border p-0 text-[0.8125rem]">
            {items.map((item) => (
              <li key={item.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2">
                {item.state === "completed" ? (
                  <StatusBadge tone="ok">Deleted</StatusBadge>
                ) : (
                  <StatusBadge tone={item.retrying ? "warning" : "pending"}>
                    {item.retrying ? "Will be tried again" : "Being deleted"}
                  </StatusBadge>
                )}
                <span className="text-fg">
                  {item.name ?? `Workspace ${(item.workspace_id ?? "").slice(-8)}`}
                </span>
                <span className="text-fg-muted">
                  {item.finished_at
                    ? `${formatDate(item.finished_at)} · ${formatCount(item.records_removed)} records and ${formatCount(item.files_removed)} files removed`
                    : `started ${formatDate(item.started_at)}`}
                </span>
              </li>
            ))}
          </ul>
        </CardContent>
      </Card>
    </section>
  );
}
