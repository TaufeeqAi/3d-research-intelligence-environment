import type { CandidateGap, GapAnalysis, GapAnalysisOutputs } from "@research/api-client";
import {
  Badge,
  Button,
  Card,
  DataTable,
  EmptyState,
  Field,
  Notice,
  Select,
  Spinner,
  StatusBadge,
  toast,
  type Column,
} from "@research/ui";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  Database,
  FileText,
  Globe,
  Lightbulb,
  ListChecks,
  ScanSearch,
  Telescope,
  TriangleAlert,
} from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { ActionError, QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { formatDate, plural } from "../../lib/format";
import { useCan } from "../../lib/hooks";
import { paths } from "../../routes";
import { useApi } from "../../session";
import { useProject } from "../projects/hooks";
import { keys, useGapAnalyses, useGapAnalysis, useProjectResults } from "./hooks";
import { TEXT_CHECK } from "./labels";
import { BackLink, Fact, Facts, IconTile, Meta, Passage, Section, SectionHeader } from "./parts";

/** What was searched and what it does not show (requirement E2), before any candidate. */
function Scope({ outputs }: { outputs: GapAnalysisOutputs }) {
  const scope = outputs.scope;
  const external = scope.external_sources.length;
  return (
    <Section
      title="What was searched"
      icon={ScanSearch}
      tone="notice"
      description="Read this before the candidates: a gap is only as wide as the search behind it."
    >
      <div className="grid gap-5 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <Facts>
          <Fact label="Papers in the project">
            {scope.papers_in_scope} ({scope.papers_indexed} indexed for search,{" "}
            {scope.papers_with_results} with reported results)
          </Fact>
          <Fact label="Other literature">
            <span className="inline-flex items-start gap-1.5">
              {external === 0 ? (
                <TriangleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-warning" />
              ) : (
                <Globe aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-fg-subtle" />
              )}
              <span>
                {external === 0
                  ? "None: no source outside this project was searched."
                  : plural(external, "external source")}
              </span>
            </span>
          </Fact>
          <Fact label="Results placed">
            {plural(outputs.counts.results, "result")} in{" "}
            {plural(outputs.counts.filled_cells, "cell")}
            {outputs.results_unplaced > 0
              ? `; ${plural(outputs.results_unplaced, "result")} could not be placed`
              : ""}
          </Fact>
          <Fact label="Corpus snapshot">
            <code className="font-mono text-xs break-all text-fg-muted">
              {scope.corpus_snapshot_id}
            </code>
          </Fact>
        </Facts>
        {outputs.limitations.length > 0 ? (
          <div className="rounded-lg border border-warning/30 bg-warning-soft/50 px-4 py-3">
            <p className="m-0 mb-2 flex items-center gap-2 text-xs font-semibold text-fg">
              <TriangleAlert aria-hidden="true" className="size-4 text-warning" />
              What this does not show
            </p>
            <ul className="m-0 grid list-disc gap-1.5 pl-5 text-[0.8125rem] text-fg-muted marker:text-warning">
              {outputs.limitations.map((limitation) => (
                <li key={limitation}>{limitation}</li>
              ))}
            </ul>
          </div>
        ) : null}
      </div>
    </Section>
  );
}

function Candidate({
  workspaceId,
  projectId,
  run,
  candidate,
}: {
  workspaceId: string;
  projectId: string;
  run: GapAnalysis;
  candidate: CandidateGap;
}) {
  const api = useApi();
  const can = useCan(workspaceId);
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const check = TEXT_CHECK[candidate.text_check.status] ?? {
    label: candidate.text_check.status,
    tone: "pending" as const,
  };
  const draft = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST(
          "/api/v1/workspaces/{workspace_id}/projects/{project_id}/hypotheses/drafts/from-gap",
          {
            params: { path: { workspace_id: workspaceId, project_id: projectId } },
            body: { gap_run_id: run.id, candidate_index: candidate.index },
          },
        ),
      ),
    onSuccess: (hypothesis) => {
      void queryClient.invalidateQueries({ queryKey: keys.hypotheses(workspaceId, projectId) });
      toast.success("Hypothesis drafted", { description: "A person checks it before review." });
      void navigate(paths.hypothesis(workspaceId, projectId, hypothesis.id));
    },
  });
  return (
    <li className="grid gap-3 px-5 py-4">
      <div className="flex flex-wrap items-start gap-3">
        <IconTile icon={Telescope} tone="warning" />
        <div className="min-w-0 flex-1">
          <p className="m-0 font-semibold break-words text-fg">
            {candidate.subject} on {candidate.setting}: no {candidate.metric} reported
          </p>
          <p className="m-0 mt-1 text-[0.8125rem] break-words text-fg-muted">
            {candidate.subject} reports {candidate.metric} on{" "}
            {candidate.subject_settings.join(", ") || "other settings"}.{" "}
            {candidate.other_subjects.length > 0
              ? `${candidate.other_subjects.join(", ")} report it on ${candidate.setting}.`
              : ""}
            {candidate.best
              ? ` Best reported on ${candidate.setting}: ${candidate.best.subject}, ${candidate.best.value_text}.`
              : ""}
          </p>
        </div>
        {can("write_claims") ? (
          <Button
            variant="soft"
            size="sm"
            disabled={draft.isPending}
            onClick={() => draft.mutate()}
            aria-label={`Draft a hypothesis: ${candidate.subject} on ${candidate.setting}`}
          >
            {draft.isPending ? <Spinner className="text-current" /> : <Lightbulb />}
            Draft a hypothesis
          </Button>
        ) : null}
      </div>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 sm:pl-11">
        <StatusBadge tone={check.tone}>{check.label}</StatusBadge>
        <Meta>
          Text search for “{candidate.text_check.query}” over{" "}
          {plural(candidate.text_check.passages_searched, "passage")}
        </Meta>
      </div>
      {candidate.text_check.mentions.length > 0 ? (
        <ul className="m-0 grid list-none gap-3 p-0 sm:pl-11">
          {candidate.text_check.mentions.map((mention) => (
            <li key={mention.chunk_id} className="grid gap-1.5">
              <p className="m-0 flex flex-wrap items-center gap-x-1.5 text-xs">
                <FileText aria-hidden="true" className="size-3.5 text-fg-subtle" />
                <Link to={paths.paper(workspaceId, mention.paper_id)} className="font-medium">
                  {mention.paper_title}
                </Link>
                <span className="text-fg-subtle">
                  · {mention.version_label}
                  {mention.section ? ` · ${mention.section}` : ""} · page {mention.page_start}
                </span>
              </p>
              <Passage>{mention.excerpt}</Passage>
            </li>
          ))}
        </ul>
      ) : null}
      <ActionError error={draft.error} />
    </li>
  );
}

function RunOutcome({ run }: { run: GapAnalysis }) {
  if (run.status === "running") return <StatusBadge tone="pending">Running</StatusBadge>;
  if (run.status !== "succeeded" || !run.outputs)
    return <StatusBadge tone="error">Failed</StatusBadge>;
  return (
    <StatusBadge tone={run.outputs.candidates.length > 0 ? "warning" : "ok"}>
      {plural(run.outputs.candidates.length, "candidate gap")}
    </StatusBadge>
  );
}

function runTitle(run: GapAnalysis): string {
  return run.outputs?.metric && typeof run.outputs.metric["name"] === "string"
    ? `Gaps for ${String(run.outputs.metric["name"])}`
    : "Gaps for every metric";
}

function candidateCount(run: GapAnalysis): number | null {
  return run.status === "succeeded" && run.outputs ? run.outputs.candidates.length : null;
}

/** Gap analyses of the project: run one, or open an earlier one. */
export function GapsPage() {
  const { workspaceId, project } = useProject();
  const api = useApi();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [metricId, setMetricId] = useState("");
  const runs = useGapAnalyses(workspaceId, project.id);
  const results = useProjectResults(workspaceId, project.id, null);
  const analyse = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/workspaces/{workspace_id}/projects/{project_id}/gap-analyses", {
          params: { path: { workspace_id: workspaceId, project_id: project.id } },
          body: { metric_id: metricId || null },
        }),
      ),
    onSuccess: (run) => {
      void queryClient.invalidateQueries({ queryKey: keys.gaps(workspaceId, project.id) });
      queryClient.setQueryData(keys.gap(workspaceId, project.id, run.id), run);
      toast.success("Gap analysis finished");
      void navigate(paths.gapAnalysis(workspaceId, project.id, run.id));
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    analyse.mutate();
  }

  const columns: Column<GapAnalysis>[] = [
    {
      id: "analysis",
      header: "Analysis",
      rowHeader: true,
      sortValue: runTitle,
      cell: (run) => (
        <Link
          to={paths.gapAnalysis(workspaceId, project.id, run.id)}
          className="font-medium text-fg hover:text-accent hover:no-underline"
        >
          {runTitle(run)}
        </Link>
      ),
    },
    {
      id: "outcome",
      header: "Outcome",
      sortValue: candidateCount,
      cell: (run) => <RunOutcome run={run} />,
    },
    {
      id: "date",
      header: "Run on",
      sortValue: (run) => run.created_at,
      cell: (run) => <span className="text-fg-muted">{formatDate(run.created_at)}</span>,
    },
  ];

  return (
    <section aria-labelledby="gaps-heading" className="grid gap-6">
      <SectionHeader
        id="gaps-heading"
        title="Gaps"
        description="Methods and settings where the project's papers report a metric for some methods but not for others. A gap names where to look; it never shows that nobody has done the work."
      />
      <Card>
        <form
          className="flex flex-wrap items-end gap-3 px-5 py-4"
          onSubmit={submit}
          aria-busy={analyse.isPending || undefined}
        >
          <Field id="gap-metric" label="Metric" className="w-full sm:w-72">
            <Select value={metricId} onChange={(event) => setMetricId(event.target.value)}>
              <option value="">Every metric</option>
              {(results.data?.metrics ?? []).map((usage) => (
                <option key={usage.metric.id} value={usage.metric.id}>
                  {usage.metric.canonical_name}
                </option>
              ))}
            </Select>
          </Field>
          <Button type="submit" variant="primary" disabled={analyse.isPending}>
            {analyse.isPending ? <Spinner className="text-current" /> : <Telescope />}
            {analyse.isPending ? "Analysing…" : "Look for gaps"}
          </Button>
          <p className="m-0 basis-full text-xs text-fg-subtle">
            Places every reported result of the project in a method by setting grid, then searches
            the text of the papers for each empty cell.
          </p>
        </form>
      </Card>
      <ActionError error={analyse.error} />
      <Section title="Earlier analyses" icon={ListChecks} flush>
        <QueryState query={runs} what="gap analyses">
          {({ items }) =>
            items.length === 0 ? (
              <div className="px-5 py-4">
                <EmptyState title="No gap analysis yet" icon={Telescope} compact>
                  Choose a metric, or keep every metric, and look for gaps to run the first one.
                </EmptyState>
              </div>
            ) : (
              <DataTable
                columns={columns}
                rows={items}
                rowKey={(run) => run.id}
                caption="Earlier gap analyses of this project"
                initialSort={{ column: "date", descending: true }}
              />
            )
          }
        </QueryState>
      </Section>
    </section>
  );
}

/** One gap analysis: the scope searched, then the candidates and their text checks. */
export function GapAnalysisPage() {
  const { workspaceId, project } = useProject();
  const { runId = "" } = useParams();
  const run = useGapAnalysis(workspaceId, project.id, runId);
  return (
    <section aria-labelledby="gap-heading" className="grid gap-6">
      <BackLink to={paths.gaps(workspaceId, project.id)}>All gap analyses</BackLink>
      <QueryState query={run} what="gap analysis">
        {(data) => (
          <div className="grid gap-6">
            <div className="grid gap-2">
              <h2
                id="gap-heading"
                className="m-0 text-xl leading-snug font-semibold tracking-tight text-fg"
              >
                Gap analysis of {formatDate(data.created_at)}
              </h2>
              <div className="flex flex-wrap items-center gap-2">
                <RunOutcome run={data} />
                <Badge tone="outline">
                  <Database aria-hidden="true" />
                  {runTitle(data)}
                </Badge>
              </div>
            </div>
            {data.status !== "succeeded" || !data.outputs ? (
              <Notice tone="error" title="The analysis did not finish">
                {data.error ? data.error.message : "No result was recorded."}
              </Notice>
            ) : (
              <>
                <Scope outputs={data.outputs} />
                {data.outputs.note ? <Notice tone="info">{data.outputs.note}</Notice> : null}
                <Section
                  title={`Candidate gaps (${data.outputs.candidates.length}${
                    data.outputs.counts.truncated ? ", more than shown" : ""
                  })`}
                  icon={Telescope}
                  description="Each candidate is checked against the text of the papers: a method may be mentioned without a reported result."
                  flush={data.outputs.candidates.length > 0}
                >
                  {data.outputs.candidates.length === 0 ? (
                    <p className="m-0 text-[0.8125rem] text-fg-muted">
                      No candidate in the searched scope. That is not evidence that every method was
                      measured everywhere.
                    </p>
                  ) : (
                    <ul className="m-0 list-none divide-y divide-border p-0">
                      {data.outputs.candidates.map((candidate) => (
                        <Candidate
                          key={candidate.index}
                          workspaceId={workspaceId}
                          projectId={project.id}
                          run={data}
                          candidate={candidate}
                        />
                      ))}
                    </ul>
                  )}
                </Section>
              </>
            )}
          </div>
        )}
      </QueryState>
    </section>
  );
}
