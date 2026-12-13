import type { IngestionJob, Upload } from "@research/api-client";
import { useQueries, useQueryClient } from "@tanstack/react-query";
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
    <section className="section" aria-labelledby={`${inputId}-heading`}>
      <h2 id={`${inputId}-heading`}>Upload papers</h2>
      <div
        className={`dropzone${dragging ? " dropzone--active" : ""}`}
        onDragOver={(event) => {
          event.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={drop}
      >
        <p>Drop PDF files here, or</p>
        <label htmlFor={inputId} className="button button--primary">
          Choose files
        </label>
        <input
          ref={input}
          id={inputId}
          className="visually-hidden"
          type="file"
          accept="application/pdf,.pdf"
          multiple
          disabled={busy}
          onChange={choose}
        />
        <p className="muted small">Uploading the same file again does not create a second copy.</p>
      </div>
      {attempts.length > 0 ? (
        <ul className="upload-list" aria-label="Uploads in this session" aria-live="polite">
          {attempts.map((attempt) => {
            const job = attempt.upload?.job ? jobById.get(attempt.upload.job.id) : undefined;
            return (
              <li key={attempt.key} className="upload-list__item">
                <span className="upload-list__name">{attempt.name}</span>
                {attempt.error ? (
                  <span className="text-error">{attempt.error}</span>
                ) : !attempt.upload ? (
                  <span className="muted">Uploading…</span>
                ) : (
                  <>
                    {!attempt.upload.created ? (
                      <span className="muted">Already in the library</span>
                    ) : null}
                    {job ? <IngestionBadge state={job.state} /> : null}
                    <Link to={paths.paper(workspaceId, attempt.upload.paper_id)}>Open paper</Link>
                  </>
                )}
              </li>
            );
          })}
        </ul>
      ) : null}
    </section>
  );
}
