import type { IngestionJob, Upload } from "@research/api-client";
import { Badge, Button, cn, Panel, Spinner } from "@research/ui";
import { useQueries, useQueryClient } from "@tanstack/react-query";
import { CircleAlert, CloudUpload, FileText, Upload as UploadIcon } from "lucide-react";
import { useId, useRef, useState, type ChangeEvent, type DragEvent } from "react";
import { Link } from "react-router";

import { IngestionBadge } from "../../components/Badges";
import { errorMessage, unwrap } from "../../lib/api";
import { isRunning } from "../../lib/format";
import { paths } from "../../routes";
import { useApi } from "../../session";

interface Attempt {
  key: string;
  name: string;
  upload?: Upload;
  error?: string;
}

/** Uploads PDFs one after another and follows each ingestion job until it settles. */
export function UploadPanel({ workspaceId }: { workspaceId: string }) {
  const api = useApi();
  const queryClient = useQueryClient();
  const inputId = useId();
  const input = useRef<HTMLInputElement>(null);
  const [attempts, setAttempts] = useState<Attempt[]>([]);
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);

  const jobs = useQueries({
    queries: attempts
      .filter((attempt) => attempt.upload?.job)
      .map((attempt) => ({
        queryKey: ["w", workspaceId, "job", attempt.upload!.job!.id],
        initialData: attempt.upload!.job!,
        queryFn: () =>
          unwrap(
            api.GET("/api/v1/workspaces/{workspace_id}/ingestion-jobs/{job_id}", {
              params: { path: { workspace_id: workspaceId, job_id: attempt.upload!.job!.id } },
            }),
          ),
        refetchInterval: (query: { state: { data?: IngestionJob } }) =>
          query.state.data && isRunning(query.state.data.state) ? 2000 : false,
      })),
  });
  const jobById = new Map(
    jobs.flatMap((result) => (result.data ? [[result.data.id, result.data] as const] : [])),
  );

  async function send(files: File[]) {
    const pdfs = files.filter((file) => file.size > 0);
    if (pdfs.length === 0) return;
    setBusy(true);
    for (const file of pdfs) {
      const key = `${file.name}-${file.size}-${Date.now()}-${Math.random()}`;
      setAttempts((current) => [{ key, name: file.name }, ...current]);
      try {
        const form = new FormData();
        form.append("file", file, file.name);
        const upload = await unwrap(
          api.POST("/api/v1/workspaces/{workspace_id}/uploads", {
            params: { path: { workspace_id: workspaceId } },
            // The browser sets the multipart boundary for FormData bodies.
            body: form as never,
          }),
        );
        setAttempts((current) => current.map((a) => (a.key === key ? { ...a, upload } : a)));
      } catch (error) {
        setAttempts((current) =>
          current.map((a) => (a.key === key ? { ...a, error: errorMessage(error) } : a)),
        );
      }
    }
    setBusy(false);
    await queryClient.invalidateQueries({ queryKey: ["w", workspaceId, "papers"] });
    await queryClient.invalidateQueries({ queryKey: ["w", workspaceId, "jobs"] });
    await queryClient.invalidateQueries({ queryKey: ["w", workspaceId, "overview"] });
  }

  function choose(event: ChangeEvent<HTMLInputElement>) {
    void send(Array.from(event.target.files ?? []));
    event.target.value = "";
  }

  function drop(event: DragEvent) {
    event.preventDefault();
    setDragging(false);
    void send(Array.from(event.dataTransfer.files));
  }

  return (
    <Panel
      title="Upload papers"
      description="Each PDF is validated, parsed, extracted, checked against its text and indexed for search."
    >
      <div
        className={cn(
          "flex flex-col items-center gap-3 rounded-xl border-[1.5px] border-dashed px-6 py-9 text-center transition-colors",
          dragging
            ? "border-accent bg-accent-soft"
            : "border-border-strong bg-surface-2/60 hover:border-fg-subtle/50",
        )}
        onDragOver={(event) => {
          event.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={drop}
      >
        <span
          aria-hidden="true"
          className="inline-flex size-11 items-center justify-center rounded-full bg-surface text-accent shadow-xs ring-1 ring-border"
        >
          <CloudUpload className="size-5" />
        </span>
        <p className="m-0 text-sm font-medium text-fg">Drop PDF files here, or</p>
        <input
          ref={input}
          id={inputId}
          className="peer sr-only"
          type="file"
          accept="application/pdf,.pdf"
          multiple
          disabled={busy}
          onChange={choose}
        />
        <Button
          asChild
          variant="primary"
          className="cursor-pointer peer-focus-visible:ring-2 peer-focus-visible:ring-ring peer-focus-visible:ring-offset-1 peer-disabled:cursor-not-allowed peer-disabled:opacity-60"
        >
          <label htmlFor={inputId}>
            <UploadIcon />
            Choose files
          </label>
        </Button>
        <p className="m-0 text-xs text-fg-subtle">
          PDF only. Uploading the same file again does not create a second copy.
        </p>
      </div>
      {attempts.length > 0 ? (
        <ul
          className="m-0 mt-4 grid list-none gap-2 p-0"
          aria-label="Uploads in this session"
          aria-live="polite"
        >
          {attempts.map((attempt) => {
            const job = attempt.upload?.job ? jobById.get(attempt.upload.job.id) : undefined;
            return (
              <li
                key={attempt.key}
                className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg border border-border bg-surface px-3 py-2.5"
              >
                <FileText aria-hidden="true" className="size-4 shrink-0 text-fg-subtle" />
                <span className="min-w-0 flex-1 text-[0.8125rem] font-medium break-all text-fg">
                  {attempt.name}
                </span>
                {attempt.error ? (
                  <span className="flex items-center gap-1.5 text-[0.8125rem] text-danger">
                    <CircleAlert aria-hidden="true" className="size-4 shrink-0" />
                    {attempt.error}
                  </span>
                ) : !attempt.upload ? (
                  <span className="flex items-center gap-1.5 text-[0.8125rem] text-fg-muted">
                    <Spinner />
                    Uploading…
                  </span>
                ) : (
                  <span className="flex flex-wrap items-center gap-2">
                    {!attempt.upload.created ? (
                      <Badge tone="neutral">Already in the library</Badge>
                    ) : null}
                    {job ? <IngestionBadge state={job.state} /> : null}
                    <Link
                      to={paths.paper(workspaceId, attempt.upload.paper_id)}
                      className="text-[0.8125rem] font-medium"
                    >
                      Open paper
                    </Link>
                  </span>
                )}
              </li>
            );
          })}
        </ul>
      ) : null}
    </Panel>
  );
}
