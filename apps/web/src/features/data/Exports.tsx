import type { DataExport } from "@research/api-client";
import {
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  EmptyState,
  StatusBadge,
  toast,
  type StatusTone,
} from "@research/ui";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Archive, Download } from "lucide-react";
import { useId } from "react";

import { ActionError, QueryState } from "../../components/QueryState";
import { useDesktop } from "../../desktop/context";
import { unwrap } from "../../lib/api";
import { formatDate, formatRelative, plural } from "../../lib/format";
import { useApi } from "../../session";
import { saveExport } from "./download";
import { isBeingPrepared, targetWord, useExports, type DataTarget } from "./hooks";
import { sizeText } from "./wording";

const STATE: Record<DataExport["state"], { label: string; tone: StatusTone }> = {
  requested: { label: "Waiting to start", tone: "pending" },
  running: { label: "Being prepared", tone: "pending" },
  ready: { label: "Ready", tone: "ok" },
  failed: { label: "Failed", tone: "error" },
  expired: { label: "Expired", tone: "pending" },
};

function DownloadButton({ item }: { item: DataExport }) {
  const api = useApi();
  const desktop = useDesktop();
  const queryClient = useQueryClient();
  const save = useMutation({
    mutationFn: () => saveExport(api, item, { desktop: desktop !== null }),
    onSuccess: (outcome) => {
      if (outcome === "cancelled") return;
      toast.success("Export downloaded", {
        description: outcome === "downloaded" ? "You find it in your Downloads folder." : undefined,
      });
    },
    // It may have expired since the list was read.
    onError: () => queryClient.invalidateQueries({ queryKey: ["w", item.workspace_id, "exports"] }),
  });
  return (
    <div className="grid justify-items-end gap-2">
      <Button
        size="sm"
        disabled={save.isPending}
        onClick={() => save.mutate()}
        aria-label={`Download the export of ${formatDate(item.created_at)}`}
      >
        <Download />
        {save.isPending ? "Downloading…" : `Download (${sizeText(item.size_bytes)})`}
      </Button>
      <ActionError error={save.error} />
    </div>
  );
}

function detail(item: DataExport): string {
  if (item.state === "failed") return "It could not be prepared. Try again, or ask an operator.";
  if (item.state === "expired") return "Its file was deleted. Create a new export if you need one.";
  if (isBeingPrepared(item)) return "You can leave this page; it is prepared on the server.";
  // The names of people are in the archive too, but they are not records of the research.
  const total = Object.entries(item.counts)
    .filter(([kind]) => kind !== "files" && kind !== "people")
    .reduce((sum, [, count]) => sum + count, 0);
  const parts = [plural(total, "record"), plural(item.counts.files ?? 0, "original file")];
  if (item.missing_files > 0) {
    parts.push(`${plural(item.missing_files, "file")} missing or damaged, listed in the manifest`);
  }
  return parts.join(" · ");
}

function ExportItem({ item }: { item: DataExport }) {
  const state = STATE[item.state];
  return (
    <li className="flex flex-wrap items-center justify-between gap-3 py-3 first:pt-0 last:pb-0">
      <div className="min-w-0">
        <p className="m-0 flex flex-wrap items-center gap-2 text-sm font-medium text-fg">
          {formatDate(item.created_at)}
          <StatusBadge tone={state.tone}>{state.label}</StatusBadge>
        </p>
        <p className="m-0 mt-0.5 text-[0.8125rem] text-fg-muted">{detail(item)}</p>
        {item.state === "ready" && item.expires_at ? (
          <p className="m-0 mt-0.5 text-xs text-fg-subtle" title={formatDate(item.expires_at)}>
            Its file is deleted {formatRelative(item.expires_at)}.
          </p>
        ) : null}
      </div>
      {item.state === "ready" ? <DownloadButton item={item} /> : null}
    </li>
  );
}

/** Creating and downloading exports of a workspace or a project. */
export function Exports({ target }: { target: DataTarget }) {
  const api = useApi();
  const queryClient = useQueryClient();
  const heading = useId();
  const exports = useExports(target);
  const { workspaceId, projectId } = target;
  const word = targetWord(target);
  const create = useMutation({
    mutationFn: () =>
      projectId
        ? unwrap(
            api.POST("/api/v1/workspaces/{workspace_id}/projects/{project_id}/exports", {
              params: { path: { workspace_id: workspaceId, project_id: projectId } },
            }),
          )
        : unwrap(
            api.POST("/api/v1/workspaces/{workspace_id}/exports", {
              params: { path: { workspace_id: workspaceId } },
            }),
          ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["w", workspaceId, "exports"] }),
  });
  const preparing = exports.data?.some(isBeingPrepared) ?? false;

  return (
    <section aria-labelledby={heading}>
      <Card>
        <CardHeader>
          <div className="min-w-0 flex-1 basis-80">
            <CardTitle id={heading}>Export</CardTitle>
            <CardDescription>
              {projectId
                ? "A ZIP file with the records of this project, its papers with what was read from them, and the original PDFs."
                : "A ZIP file with every record of this workspace and the original PDFs."}{" "}
              Other software can read it. It holds no passwords or provider keys.
            </CardDescription>
          </div>
          <Button
            variant="primary"
            disabled={create.isPending || preparing}
            onClick={() => create.mutate()}
          >
            <Archive />
            {preparing ? "Export in progress" : `Export this ${word}`}
          </Button>
        </CardHeader>
        <CardContent className="grid gap-3">
          <ActionError error={create.error} />
          <QueryState query={exports} what="exports">
            {(items) =>
              items.length === 0 ? (
                <EmptyState title="No exports yet" icon={Archive}>
                  An export is prepared in the background and can be downloaded for a few days.
                </EmptyState>
              ) : (
                <ul
                  aria-label="Exports"
                  aria-live="polite"
                  className="m-0 list-none divide-y divide-border p-0"
                >
                  {items.map((item) => (
                    <ExportItem key={item.id} item={item} />
                  ))}
                </ul>
              )
            }
          </QueryState>
        </CardContent>
      </Card>
    </section>
  );
}
