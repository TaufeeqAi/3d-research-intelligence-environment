import type { IngestionJob, Upload } from "@research/api-client";
import { Badge, Button, cn, Panel, Spinner } from "@research/ui";
import { useQueries, useQueryClient } from "@tanstack/react-query";
import { CircleAlert, CloudUpload, FileText, Upload as UploadIcon } from "lucide-react";
import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ChangeEvent,
  type DragEvent,
} from "react";
import { Link } from "react-router";

import { IngestionBadge } from "../../components/Badges";
import { DesktopError, importProblem, type PickedFile } from "../../desktop/bridge";
import { useDesktop } from "../../desktop/context";
import { useImportQueue, useNotifier } from "../../desktop/services";
import { errorMessage, unwrap } from "../../lib/api";
import { isRunning } from "../../lib/format";
import { pause, waitBeforeRetry } from "../../lib/waiting";
import { paths } from "../../routes";
import { useApi } from "../../session";
import { jobInterval } from "./jobInterval";

interface Attempt {
  key: string;
  name: string;
  upload?: Upload;
  error?: string;
  /** The server asked to wait this many seconds before the file is sent again. */
  waiting?: number;
}

/** How often one file is sent before its error is shown. */
const TRIES = 6;

/** A PDF chosen in the browser, or one chosen or dropped in the desktop app (a handle). */
type Source = File | PickedFile;

function isPicked(source: Source): source is PickedFile {
  return !(source instanceof File);
}

/**
 * Uploads PDFs one after another and follows each ingestion job until it settles. In the
 * desktop app the files come from the native file chooser, the File menu or a drop on the
 * window (desktop.md §2), and go through the same upload call.
 */
export function UploadPanel({ workspaceId }: { workspaceId: string }) {
  const api = useApi();
  const bridge = useDesktop();
  const queue = useImportQueue();
  const notifier = useNotifier();
  const queryClient = useQueryClient();
  const inputId = useId();
  const input = useRef<HTMLInputElement>(null);
  const [attempts, setAttempts] = useState<Attempt[]>([]);
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);

  const jobKey = (id: string) => ["w", workspaceId, "job", id];
  const running = attempts.filter(({ upload }) => {
    const job =
      upload?.job && (queryClient.getQueryData<IngestionJob>(jobKey(upload.job.id)) ?? upload.job);
    return job && isRunning(job.state);
  }).length;
  const jobs = useQueries({
    queries: attempts
      .filter((attempt) => attempt.upload?.job)
      .map((attempt) => ({
        queryKey: jobKey(attempt.upload!.job!.id),
        initialData: attempt.upload!.job!,
        queryFn: () =>
          unwrap(
            api.GET("/api/v1/workspaces/{workspace_id}/ingestion-jobs/{job_id}", {
              params: { path: { workspace_id: workspaceId, job_id: attempt.upload!.job!.id } },
            }),
          ),
        refetchInterval: (query: { state: { data?: IngestionJob } }) =>
          query.state.data && isRunning(query.state.data.state) ? jobInterval(running) : false,
      })),
  });
  const jobById = new Map(
    jobs.flatMap((result) => (result.data ? [[result.data.id, result.data] as const] : [])),
  );

  async function send(sources: Source[]) {
    const pdfs = sources.filter((source) => source.size > 0);
    // An empty file is not sent; a desktop handle for it is given back.
    forget(sources.filter((source) => source.size === 0));
    if (pdfs.length === 0) return;
    setBusy(true);
    const closed = closing.current.signal;
    for (const [index, source] of pdfs.entries()) {
      if (closed.aborted) {
        // The page closed (signed out, another workspace): the rest is not uploaded.
        forget(pdfs.slice(index));
        return;
      }
      const key = `${source.name}-${source.size}-${Date.now()}-${Math.random()}`;
      const update = (change: Partial<Attempt>) =>
        setAttempts((current) => current.map((a) => (a.key === key ? { ...a, ...change } : a)));
      setAttempts((current) => [{ key, name: source.name }, ...current]);
      try {
        // A desktop handle is read once, right before its upload.
        const file = isPicked(source)
          ? new File([await bridge!.importRead(source.token)], source.name, {
              type: "application/pdf",
            })
          : source;
        const upload = await sendPatiently(file, closed, (waiting) => update({ waiting }));
        if (upload === null) continue; // the page closed while it waited
        if (upload.job) notifier?.rememberJobName(upload.job.id, source.name);
        update({ upload });
      } catch (error) {
        update({
          error: error instanceof DesktopError ? importProblem(error) : errorMessage(error),
        });
      }
    }
    setBusy(false);
    await queryClient.invalidateQueries({ queryKey: ["w", workspaceId, "papers"] });
    await queryClient.invalidateQueries({ queryKey: ["w", workspaceId, "jobs"] });
    await queryClient.invalidateQueries({ queryKey: ["w", workspaceId, "overview"] });
  }

  /**
   * Sends one file, and again when the server asks to wait: somebody who drops a folder of two
   * hundred papers should find all of them, not the first hundred and an error for each of the
   * others. Null when the page closed in the meantime.
   */
  async function sendPatiently(
    file: File,
    closed: AbortSignal,
    onWait: (seconds: number | undefined) => void,
  ): Promise<Upload | null> {
    for (let tries = 1; ; tries += 1) {
      const form = new FormData();
      form.append("file", file, file.name);
      try {
        return await unwrap(
          api.POST("/api/v1/workspaces/{workspace_id}/uploads", {
            params: { path: { workspace_id: workspaceId } },
            // The browser sets the multipart boundary for FormData bodies.
            body: form as never,
          }),
        );
      } catch (error) {
        const seconds = waitBeforeRetry(error);
        if (seconds === null || tries === TRIES) throw error;
        onWait(seconds);
        await pause(seconds, closed);
        if (closed.aborted) return null;
        onWait(undefined);
      }
    }
  }

  /** Gives back the handles of desktop files that will not be read. */
  function forget(sources: Source[]) {
    const tokens = sources.filter(isPicked).map((source) => source.token);
    if (bridge && tokens.length > 0) void bridge.importDiscard(tokens).catch(() => undefined);
  }

  // Aborted when the page closes: signed out, or another workspace.
  const closing = useRef(new AbortController());
  useEffect(() => {
    const controller = new AbortController();
    closing.current = controller;
    return () => controller.abort();
  }, []);

  // Files from the File menu or a drop on the window, queued for this workspace.
  const sendLatest = useRef(send);
  useLayoutEffect(() => {
    sendLatest.current = send;
  });
  useEffect(
    () =>
      queue?.watch(workspaceId, () => {
        const files = queue.take(workspaceId);
        if (files.length > 0) void sendLatest.current(files);
      }),
    [queue, workspaceId],
  );

  async function pick() {
    if (!bridge) return;
    try {
      await send(await bridge.importPickPdfs());
    } catch (error) {
      setAttempts((current) => [
        {
          key: `chooser-${Date.now()}`,
          name: "File chooser",
          error: error instanceof Error ? error.message : "The file chooser could not open.",
        },
        ...current,
      ]);
    }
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
        {bridge ? (
          <Button variant="primary" disabled={busy} onClick={() => void pick()}>
            <UploadIcon />
            Choose files
          </Button>
        ) : (
          <>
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
          </>
        )}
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
                    {attempt.waiting === undefined
                      ? "Uploading…"
                      : `The server asks to wait. Trying again in ${attempt.waiting} s…`}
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
