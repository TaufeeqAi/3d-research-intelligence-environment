import {
  readServerSentEvents,
  type Problem,
  type ResearchRun,
  type RetrievalMode,
  type RetrievalPath,
} from "@research/api-client";
import { Notice } from "@research/ui";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState, type FormEvent } from "react";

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

  // Leaving the page stops listening; the run itself finishes and is kept in the history.
  useEffect(() => () => controller.current?.abort(), []);

  async function ask(text: string) {
    controller.current?.abort();
    const abort = new AbortController();
    controller.current = abort;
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
          setRun(JSON.parse(event.data) as ResearchRun);
        } else if (event.event === "error") {
          const problem = parse(event.data) as Partial<Problem>;
          setFailure(problem.detail ?? "The run stopped unexpectedly.");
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
    <div className="stack">
      <section aria-labelledby="ask-heading" className="section">
        <h2 id="ask-heading">Ask a question</h2>
        <p className="muted small">
          Answers use only the papers in this project. Every statement cites the passages it rests
          on; statements the passages do not support are left out and listed with the reason.
        </p>
        <form className="form" onSubmit={submit}>
          <div className="field">
            <label htmlFor="question">Question</label>
            <textarea
              id="question"
              rows={3}
              required
              maxLength={2000}
              value={question}
              placeholder="For example: Which methods report FVD on BAIR Robot Pushing, and under what conditions?"
              onChange={(event) => setQuestion(event.target.value)}
            />
          </div>
          <div className="field field--inline">
            <label htmlFor="ask-mode">Retrieval</label>
            <select
              id="ask-mode"
              value={mode}
              onChange={(event) => setMode(event.target.value as RetrievalMode | "")}
            >
              {MODES.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </div>
          <div className="actions">
            <button type="submit" className="button button--primary" disabled={busy}>
              {busy ? "Working…" : "Ask"}
            </button>
            {busy ? (
              <button type="button" className="button button--quiet" onClick={stop}>
                Stop waiting
              </button>
            ) : null}
          </div>
        </form>
      </section>
      {stages.length > 0 || busy ? (
        <section aria-labelledby="progress-heading" className="section">
          <h2 id="progress-heading" className="small-heading">
            Progress
          </h2>
          <ol className="progress" aria-live="polite" aria-busy={busy}>
            {stages.map((stage, index) => (
              <li key={index}>{stage}</li>
            ))}
            {busy ? <li className="muted">Working…</li> : null}
          </ol>
        </section>
      ) : null}
      {failure ? (
        <Notice tone="error" title="The question could not be answered">
          {failure}
        </Notice>
      ) : null}
      {run ? (
        <section aria-labelledby="answer-heading" className="section">
          <h2 id="answer-heading">{run.question}</h2>
          <AnswerView workspaceId={workspaceId} run={run} projectName={project.name} linkToRun />
        </section>
      ) : null}
    </div>
  );
}
