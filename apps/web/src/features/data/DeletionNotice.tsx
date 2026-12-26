import type { Deletion } from "@research/api-client";
import { Button, Notice, toast } from "@research/ui";
import { useMutation } from "@tanstack/react-query";

import { ActionError } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { formatDate } from "../../lib/format";
import { useApi } from "../../session";
import { openDeletion, useDeletions, useRefreshAfterDeletion } from "./hooks";
import { pendingTitle } from "./wording";

const STEP_TEXT: Record<Deletion["step"], string> = {
  stop: "Waiting for work that is still running to end.",
  files: "Deleting the stored files.",
  vectors: "Deleting the search index entries.",
  rows: "Deleting the records.",
  verify: "Checking that nothing is left.",
};

function CancelDeletion({ deletion, what }: { deletion: Deletion; what: string }) {
  const api = useApi();
  const refresh = useRefreshAfterDeletion(deletion.workspace_id ?? "");
  const cancel = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/workspaces/{workspace_id}/deletions/{deletion_id}/cancel", {
          params: {
            path: { workspace_id: deletion.workspace_id ?? "", deletion_id: deletion.id },
          },
        }),
      ),
    onSuccess: async () => {
      toast.success(`The ${what} will not be deleted`);
      await refresh();
    },
    // Someone else may have cancelled it, or it has begun: show how it stands now.
    onError: () => refresh(),
  });
  return (
    <div className="mt-2 grid justify-items-start gap-2">
      <Button size="sm" disabled={cancel.isPending} onClick={() => cancel.mutate()}>
        {cancel.isPending ? "Cancelling…" : "Cancel the deletion"}
      </Button>
      <ActionError error={cancel.error} />
    </div>
  );
}

/** What is happening to a target that is going away, and the way to stop it while there is one. */
export function DeletionNotice({
  deletion,
  className,
}: {
  deletion: Deletion;
  className?: string;
}) {
  const what = deletion.kind === "project" ? "project" : "workspace";
  if (deletion.state === "running") {
    return (
      <Notice tone="warning" title={`This ${what} is being deleted`} className={className}>
        <p className="m-0">
          {deletion.retrying
            ? "A part of the system did not answer. The deletion is tried again automatically and continues where it stopped."
            : STEP_TEXT[deletion.step]}{" "}
          It can no longer be cancelled.
        </p>
      </Notice>
    );
  }
  return (
    <Notice tone="warning" title={pendingTitle(what, deletion.execute_after)} className={className}>
      <p className="m-0">
        On {formatDate(deletion.execute_after)} everything in it is deleted for good. Until then you
        can read and export it, but nothing new can be added.
        {deletion.can_cancel ? "" : " An administrator can still cancel this."}
      </p>
      {deletion.can_cancel ? <CancelDeletion deletion={deletion} what={what} /> : null}
    </Notice>
  );
}

/** The notice of a workspace, or of a project in it; nothing when no deletion is open. */
export function PendingDeletion({
  workspaceId,
  projectId,
  className,
}: {
  workspaceId: string;
  projectId?: string;
  className?: string;
}) {
  const deletions = useDeletions(workspaceId);
  const open = openDeletion(deletions.data?.items, projectId);
  return open ? <DeletionNotice deletion={open} className={className} /> : null;
}
