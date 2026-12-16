import {
  readServerSentEvents,
  type Problem,
  type ResearchRun,
  type RetrievalMode,
  type RetrievalPath,
} from "@research/api-client";
import {
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Field,
  Notice,
  Select,
  Spinner,
  Textarea,
} from "@research/ui";
import { useQueryClient } from "@tanstack/react-query";
import { CircleCheck, MessageSquareText, Sparkles, Square } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";

import { useNotifier } from "../../desktop/services";
import { errorMessage, unwrap } from "../../lib/api";
import { RETRIEVAL_PATH, plural } from "../../lib/format";
import { useApi } from "../../session";
import { AnswerView } from "./AnswerView";
import { useProject } from "./hooks";

type Data = Record<string, unknown>;

function count(data: Data, key: string): number {
  const value = data[key];
  return typeof value === "number" ? value : 0;
}

/** One finished stage of a streamed run, as a sentence. */
function stageText(stage: string, data: Data): string | null {
  switch (stage) {
    case "started":
      return `Searching the ${plural(count(data, "papers_in_scope"), "paper")} in this project.`;
    case "retrieved": {
      const queries = Array.isArray(data.queries) ? data.queries.length : 0;
      const mode = typeof data.mode === "string" ? data.mode : "hybrid";
      const extra = (Array.isArray(data.paths) ? data.paths : [])
        .filter((path): path is RetrievalPath => typeof path === "string" && path in RETRIEVAL_PATH)
        .filter((path) => path !== "text")
        .map((path) => RETRIEVAL_PATH[path].toLowerCase());
      const also = extra.length > 0 ? `, also searching ${extra.join(" and ")}` : "";
      return `Found ${plural(count(data, "passages"), "passage")} with ${mode} retrieval (${plural(queries, "query", "queries")})${also}.`;
    }
    case "drafted":
      return `Drafted ${plural(count(data, "statements"), "statement")} citing those passages.`;
    case "checked":
      return `Checked each statement against its sources: ${count(data, "supported")} supported, ${count(data, "unsupported")} left out.`;
    case "counterevidence": {
      if (data.status === "failed")
        return "The search for counter-evidence failed; none is reported.";
      if (data.status !== "completed") return "No statement to search counter-evidence for.";
      const found = count(data, "found");
      return `Searched the same papers for counter-evidence to ${plural(count(data, "searched"), "statement")}: ${found > 0 ? `${plural(found, "passage")} may contradict or qualify them` : "none found in the searched scope"}.`;
    }
    default:
      return null;
  }
}

function parse(data: string): Data {
  try {
    const value: unknown = JSON.parse(data);
    return typeof value === "object" && value !== null ? (value as Data) : {};
  } catch {
    return {};
  }
}

const MODES: { value: RetrievalMode | ""; label: string }[] = [
  { value: "", label: "Default (hybrid)" },
  { value: "hybrid", label: "Hybrid: keywords and meaning" },
  { value: "keyword", label: "Keywords only" },
  { value: "dense", label: "Meaning only" },
];

/** Starting points for a question; choosing one only fills in the question. */
const EXAMPLES = [
  "Which methods report FVD on BAIR Robot Pushing, and under what conditions?",
  "What are the main limitations the authors acknowledge?",
  "Which datasets are used to evaluate world models, and for which tasks?",
];

export function AskPanel() {
  const { workspaceId, project } = useProject();
  const api = useApi();
  const queryClient = useQueryClient();
  const [question, setQuestion] = useState("");
  const [mode, setMode] = useState<RetrievalMode | "">("");
  const [stages, setStages] = useState<string[]>([]);
  const [run, setRun] = useState<ResearchRun | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const controller = useRef<AbortController | null>(null);
  // The desktop app tells the person when an answer finishes while they are elsewhere.
  const notifier = useNotifier();

  // Leaving the page stops listening; the run itself finishes and is kept in the history.
  useEffect(() => () => controller.current?.abort(), []);

  async function ask(text: string) {
    controller.current?.abort();
    const abort = new AbortController();
    controller.current = abort;
    const started = Date.now();
    setBusy(true);
    setStages([]);
    setRun(null);
    setFailure(null);
    try {
      const stream = await unwrap(
        api.POST("/api/v1/workspaces/{workspace_id}/projects/{project_id}/research-runs/stream", {
          params: { path: { workspace_id: workspaceId, project_id: project.id } },
          body: { question: text, mode: mode || null },
          parseAs: "stream",
          signal: abort.signal,
        }),
      );
      if (!stream) throw new Error("The answer stream was empty.");
      for await (const event of readServerSentEvents(stream)) {
        if (event.event === "completed") {
          const finished = JSON.parse(event.data) as ResearchRun;
          setRun(finished);
          notifier?.runFinished(finished);
        } else if (event.event === "error") {
          const problem = parse(event.data) as Partial<Problem>;
          setFailure(problem.detail ?? "The run stopped unexpectedly.");
          notifier?.runFinished({ id: `stream-${started}`, status: "failed", question: text });
        } else {
          const sentence = stageText(event.event, parse(event.data));
          if (sentence) setStages((current) => [...current, sentence]);
        }
      }
    } catch (error) {
      if (!abort.signal.aborted) setFailure(errorMessage(error));
    } finally {
      if (controller.current === abort) {
        controller.current = null;
        setBusy(false);
      }
      void queryClient.invalidateQueries({
        queryKey: ["w", workspaceId, "project", project.id, "runs"],
      });
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    const text = question.trim();
    if (text && !busy) void ask(text);
  }

  function stop() {
    controller.current?.abort();
    controller.current = null;
    setBusy(false);
    setStages((current) => [
      ...current,
      "Stopped waiting. The run continues and will appear under Saved answers.",
    ]);
  }

  return (
    <div className="grid gap-6">
      <section aria-labelledby="ask-heading">
        <Card>
          <CardHeader>
            <div>
              <CardTitle id="ask-heading">Ask a question</CardTitle>
              <CardDescription>
                Answers use only the papers in this project. Every statement cites the passages it
                rests on; statements the passages do not support are left out and listed with the
                reason.
              </CardDescription>
            </div>
          </CardHeader>
          <CardContent>
            <form className="grid gap-4" onSubmit={submit}>
              <Field label="Question" id="question">
                <Textarea
                  rows={3}
                  required
                  maxLength={2000}
                  value={question}
                  className="resize-y text-[0.9375rem]"
                  placeholder="For example: Which methods report FVD on BAIR Robot Pushing, and under what conditions?"
                  onChange={(event) => setQuestion(event.target.value)}
                  onKeyDown={(event) => {
                    // Ctrl or Cmd + Enter asks, as in most question boxes.
                    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
                      event.preventDefault();
                      event.currentTarget.form?.requestSubmit();
                    }
                  }}
                />
              </Field>
              {question.trim() === "" && !busy ? (
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-xs text-fg-subtle">Try:</span>
                  {EXAMPLES.map((example) => (
                    <button
                      key={example}
                      type="button"
                      className="inline-block h-7 max-w-full cursor-pointer truncate rounded-full border border-border bg-surface px-3 text-xs leading-[1.625rem] text-fg-muted transition-colors hover:border-border-strong hover:bg-surface-2 hover:text-fg"
                      onClick={() => setQuestion(example)}
                    >
                      {example}
                    </button>
                  ))}
                </div>
              ) : null}
              <div className="flex flex-wrap items-end justify-between gap-3">
                <Field label="Retrieval" id="ask-mode" inline className="text-[0.8125rem]">
                  <Select
                    className="w-64"
                    value={mode}
                    onChange={(event) => setMode(event.target.value as RetrievalMode | "")}
                  >
                    {MODES.map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </Select>
                </Field>
                <div className="flex items-center gap-2">
                  {busy ? (
                    <Button variant="ghost" onClick={stop}>
                      <Square />
                      Stop waiting
                    </Button>
                  ) : null}
                  <Button type="submit" variant="primary" disabled={busy}>
                    {busy ? <Spinner className="text-accent-fg" /> : <Sparkles />}
                    {busy ? "Working…" : "Ask"}
                  </Button>
                </div>
              </div>
            </form>
          </CardContent>
        </Card>
      </section>
      {stages.length > 0 || busy ? (
        <section aria-labelledby="progress-heading">
          <Card>
            <CardContent>
              <h2
                id="progress-heading"
                className="m-0 mb-3 text-[0.6875rem] font-semibold tracking-wide text-fg-subtle uppercase"
              >
                Progress
              </h2>
              <ol
                className="m-0 grid list-none gap-2 p-0 text-[0.8125rem]"
                aria-live="polite"
                aria-busy={busy}
              >
                {stages.map((stage, index) => (
                  <li key={index} className="flex items-start gap-2.5">
                    <CircleCheck
                      aria-hidden="true"
                      className="mt-0.5 size-4 shrink-0 text-success"
                    />
                    <span className="text-fg">{stage}</span>
                  </li>
                ))}
                {busy ? (
                  <li className="flex items-center gap-2.5 text-fg-muted">
                    <Spinner className="text-accent" />
                    <span>Working…</span>
                  </li>
                ) : null}
              </ol>
            </CardContent>
          </Card>
        </section>
      ) : null}
      {failure ? (
        <Notice tone="error" title="The question could not be answered">
          {failure}
        </Notice>
      ) : null}
      {run ? (
        <section aria-labelledby="answer-heading">
          <Card>
            <CardHeader>
              <div className="flex min-w-0 items-start gap-3">
                <span
                  aria-hidden="true"
                  className="mt-0.5 inline-flex size-8 shrink-0 items-center justify-center rounded-lg bg-accent-soft text-accent-soft-fg"
                >
                  <MessageSquareText className="size-4" />
                </span>
                <h2 id="answer-heading" className="m-0 text-base leading-7">
                  {run.question}
                </h2>
              </div>
            </CardHeader>
            <CardContent>
              <AnswerView
                workspaceId={workspaceId}
                run={run}
                projectName={project.name}
                linkToRun
              />
            </CardContent>
          </Card>
        </section>
      ) : null}
    </div>
  );
}
