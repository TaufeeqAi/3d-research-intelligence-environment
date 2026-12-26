import type {
  Answer,
  AnswerCitation,
  AnswerStatement,
  ComparedResult,
  CounterEvidence,
  CounterFinding,
  ResearchRun,
} from "@research/api-client";
import { Badge, Button, Notice, StatusBadge, type StatusTone } from "@research/ui";
import {
  BookOpen,
  CircleCheck,
  CircleSlash,
  Clock,
  Download,
  Link2,
  ListX,
  ScanSearch,
  ShieldAlert,
} from "lucide-react";
import type { ReactNode } from "react";
import { Link } from "react-router";

import { RetractionTag } from "../../components/Badges";
import { EvidenceLink } from "../../components/EvidenceLink";
import {
  answerToMarkdown,
  counterJudgeText,
  downloadText,
  fileStem,
  NONE_FOUND,
  NOTE_TITLE,
} from "../../lib/export";
import { RETRIEVAL_PATH, VERIFICATION, formatDate, humanize, plural } from "../../lib/format";
import { isOverImage, OVER_IMAGE_WARNING } from "../../lib/visibility";
import { paths } from "../../routes";
import { resultAnchor } from "./anchors";
import { ReportedResults } from "./ReportedResults";

const STATUS: Record<Answer["status"], { label: string; tone: StatusTone }> = {
  answered: { label: "Answered", tone: "ok" },
  partially_answered: { label: "Partly answered", tone: "warning" },
  insufficient_evidence: { label: "Not answerable from these papers", tone: "pending" },
};

/** The reasons the answer checks give for leaving a statement out. */
const REASON: Record<string, string> = {
  no_valid_citation: "none of its citations could be found in the retrieved passages",
  number_not_in_evidence: "a number in it does not appear in the cited passages",
  support_not_checked: "no support checker was available to confirm it",
  not_supported: "the support check found the cited passages do not establish it",
};

function reasonText(reason: string): string {
  return REASON[reason] ?? humanize(reason);
}

function pages(citation: AnswerCitation): string {
  return citation.page_start === citation.page_end
    ? `page ${citation.page_start}`
    : `pages ${citation.page_start}–${citation.page_end}`;
}

function anchor(runId: string, number: number): string {
  return `source-${runId}-${number}`;
}

/** A titled part of an answer, separated from the one before by a rule. */
function AnswerSection({
  id,
  title,
  icon,
  meta,
  children,
}: {
  id: string;
  title: string;
  icon: ReactNode;
  meta?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section aria-labelledby={id} className="border-t border-border pt-5">
      <div className="mb-3 flex flex-wrap items-center gap-x-3 gap-y-1">
        <h3
          id={id}
          className="m-0 flex items-center gap-2 text-sm font-semibold text-fg [&_svg]:size-4 [&_svg]:text-fg-subtle"
        >
          {icon}
          {title}
        </h3>
        {meta}
      </div>
      {children}
    </section>
  );
}

/** A quoted passage of a paper, marked like the highlight in the reader. */
function Passage({ children }: { children: ReactNode }) {
  return (
    <blockquote className="m-0 my-2 rounded-r-lg border-l-[3px] border-highlight-border bg-surface-2 px-3.5 py-2.5 text-[0.8125rem] leading-relaxed whitespace-pre-wrap text-fg">
      {children}
    </blockquote>
  );
}

function SourceList({
  workspaceId,
  run,
  citations,
}: {
  workspaceId: string;
  run: ResearchRun;
  citations: AnswerCitation[];
}) {
  return (
    <AnswerSection id={`sources-${run.id}`} title="Sources" icon={<BookOpen aria-hidden="true" />}>
      <ol className="m-0 grid list-none gap-3 p-0">
        {citations.map((citation) => (
          <li
            key={citation.number}
            id={anchor(run.id, citation.number)}
            value={citation.number}
            className="flex scroll-mt-24 gap-3 rounded-lg border border-border p-3.5 transition-shadow target:border-accent target:ring-2 target:ring-ring"
          >
            <span
              aria-hidden="true"
              className="inline-flex size-6 shrink-0 items-center justify-center rounded-md bg-accent-soft text-xs font-semibold text-accent-soft-fg"
            >
              {citation.number}
            </span>
            <div className="min-w-0 flex-1">
              <div className="text-[0.8125rem]">
                <Link
                  to={paths.paper(workspaceId, citation.paper_id, {
                    version: citation.paper_version_id,
                  })}
                  className="font-medium text-fg hover:text-accent"
                >
                  {citation.paper_title}
                </Link>
                <RetractionTag status={citation.retraction_status} />
                <span className="text-fg-subtle">
                  {" "}
                  · {citation.version_label}
                  {citation.section ? ` · ${citation.section}` : ""} · {pages(citation)}
                </span>
              </div>
              <Passage>{citation.display_text || citation.exact_text}</Passage>
              {isOverImage(citation.layers) ? (
                <Notice tone="warning" className="mb-2 px-3 py-2 text-xs">
                  {OVER_IMAGE_WARNING}
                </Notice>
              ) : null}
              <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
                <span className="inline-flex items-center gap-1.5 text-xs text-fg-subtle">
                  <CircleCheck aria-hidden="true" className="size-3.5" />
                  {VERIFICATION[citation.verification_status] ??
                    humanize(citation.verification_status)}
                </span>
                <EvidenceLink
                  workspaceId={workspaceId}
                  spanId={citation.span_id}
                  versionId={citation.paper_version_id}
                />
              </div>
            </div>
          </li>
        ))}
      </ol>
    </AnswerSection>
  );
}

const RELATION: Record<CounterFinding["relation"], { label: string; tone: "warning" | "info" }> = {
  contradicts: { label: "May contradict", tone: "warning" },
  qualifies: { label: "Qualifies", tone: "info" },
};

function findingPages(finding: CounterFinding): string {
  return finding.page_start === finding.page_end
    ? `page ${finding.page_start}`
    : `pages ${finding.page_start}–${finding.page_end}`;
}

/**
 * What speaks against the answer (requirement C4): for each supported statement, the passages
 * of the same papers that may contradict or qualify it, or "none found in the searched scope".
 * A search that failed or did not run says so; silence is never shown as agreement.
 */
function CounterEvidenceSection({
  workspaceId,
  run,
  counter,
}: {
  workspaceId: string;
  run: ResearchRun;
  counter: CounterEvidence;
}) {
  let body;
  if (counter.status === "failed") {
    body = (
      <Notice tone="warning" title="The search for counter-evidence failed">
        {counter.reason ? `${counter.reason}. ` : ""}None is reported, so this answer has not been
        checked against what speaks against it.
      </Notice>
    );
  } else if (counter.status === "not_run") {
    body = (
      <p className="m-0 text-[0.8125rem] text-fg-muted">
        Not searched{counter.reason ? `: ${counter.reason}` : ""}. This answer has not been checked
        against what speaks against it.
      </p>
    );
  } else if (counter.status === "nothing_to_search") {
    body = (
      <p className="m-0 text-[0.8125rem] text-fg-muted">
        No statement was supported, so no counter-evidence was searched for.
      </p>
    );
  } else {
    body = (
      <div className="grid gap-3">
        {counter.summary ? <p className="m-0 text-sm text-fg">{counter.summary}</p> : null}
        <p className="m-0 text-xs text-fg-subtle">
          {counter.scope}
          {counter.judge ? ` Judged by ${counterJudgeText(counter.judge)}.` : ""}
        </p>
        <ul className="m-0 grid list-none gap-3 p-0">
          {counter.searches.map((search) => (
            <li key={search.key} className="rounded-lg border border-border p-3.5">
              <p className="m-0 text-[0.8125rem] text-fg">
                <span className="text-xs font-medium tracking-wide text-fg-subtle uppercase">
                  Against:{" "}
                </span>
                {search.statement}
              </p>
              {search.findings.length === 0 ? (
                <p className="m-0 mt-2 inline-flex items-center gap-1.5 text-xs text-fg-muted">
                  <CircleSlash aria-hidden="true" className="size-3.5 text-fg-subtle" />
                  {search.note ?? NONE_FOUND}
                </p>
              ) : (
                <ul className="m-0 mt-3 grid list-none gap-3 p-0">
                  {search.findings.map((finding) => (
                    <li
                      key={finding.span_id}
                      className="rounded-lg bg-surface-2/60 p-3 ring-1 ring-border"
                    >
                      <div className="flex flex-wrap items-start gap-2">
                        <Badge tone={RELATION[finding.relation].tone}>
                          {RELATION[finding.relation].label}
                        </Badge>
                        <p className="m-0 min-w-0 flex-1 text-[0.8125rem] text-fg">
                          {finding.reason}
                        </p>
                      </div>
                      <Passage>{finding.display_text || finding.exact_text}</Passage>
                      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
                        <span className="text-xs text-fg-subtle">
                          <Link
                            to={paths.paper(workspaceId, finding.paper_id, {
                              version: finding.paper_version_id,
                            })}
                            className="font-medium"
                          >
                            {finding.paper_title}
                          </Link>
                          <RetractionTag status={finding.retraction_status} /> ·{" "}
                          {finding.version_label}
                          {finding.section ? ` · ${finding.section}` : ""} · {findingPages(finding)}
                        </span>
                        <EvidenceLink
                          workspaceId={workspaceId}
                          spanId={finding.span_id}
                          versionId={finding.paper_version_id}
                        />
                      </div>
                    </li>
                  ))}
                </ul>
              )}
              {search.unlocated > 0 ? (
                <p className="m-0 mt-2 text-xs text-fg-subtle">
                  {plural(search.unlocated, "passage")} the judge named could not be found in the
                  papers and {search.unlocated === 1 ? "is" : "are"} not shown.
                </p>
              ) : null}
            </li>
          ))}
        </ul>
      </div>
    );
  }
  return (
    <AnswerSection
      id={`counter-${run.id}`}
      title="Counter-evidence"
      icon={<ShieldAlert aria-hidden="true" />}
    >
      {body}
    </AnswerSection>
  );
}

interface StatedResult {
  metric: string;
  row: ComparedResult;
}

/** The reported results an answer compares, by result id. */
function statedResults(answer: Answer): Map<string, StatedResult> {
  const found = new Map<string, StatedResult>();
  for (const comparison of answer.comparisons) {
    for (const row of comparison.rows) {
      found.set(row.result_id, { metric: comparison.metric_name, row });
    }
  }
  return found;
}

/** Links from a statement to the reported results whose value it states. */
function StatementResults({
  runId,
  statement,
  results,
}: {
  runId: string;
  statement: AnswerStatement;
  results: Map<string, StatedResult>;
}) {
  const stated = statement.results
    .map((resultId) => results.get(resultId))
    .filter((item): item is StatedResult => item !== undefined);
  if (stated.length === 0) return null;
  return (
    <span className="ml-1.5 inline-flex flex-wrap gap-1 align-baseline">
      {stated.map(({ metric, row }) => (
        <a
          key={row.result_id}
          href={`#${resultAnchor(runId, row.result_id)}`}
          className="inline-flex items-center rounded-full border border-border bg-surface px-2 text-[0.6875rem] leading-5 font-medium whitespace-nowrap text-fg-muted no-underline hover:border-accent hover:text-accent hover:no-underline"
          title="The reported result this statement states, with its conditions"
        >
          {metric} {row.value_text}
          {row.subject ? ` · ${row.subject}` : ""}
        </a>
      ))}
    </span>
  );
}

function Paths({ workspaceId, answer }: { workspaceId: string; answer: Answer }) {
  const { paths: used, path_reasons: reasons, communities } = answer.coverage;
  return (
    <>
      <div>
        <dt>Searched</dt>
        <dd>
          <ul className="m-0 grid gap-1 pl-4">
            {used.map((path) => (
              <li key={path}>
                {RETRIEVAL_PATH[path]}
                {path !== "text" && reasons[path] ? (
                  <span className="text-fg-subtle"> — {reasons[path]}</span>
                ) : null}
              </li>
            ))}
          </ul>
        </dd>
      </div>
      {communities.length > 0 ? (
        <div>
          <dt>Themes consulted</dt>
          <dd>
            <ul className="m-0 grid gap-1 pl-4">
              {communities.map((community) => (
                <li key={`${community.path}-${community.id}`}>
                  <Link to={paths.theme(workspaceId, community.id)}>{community.title}</Link>
                  <span className="text-fg-subtle">
                    {" "}
                    · {RETRIEVAL_PATH[community.path]}
                    {community.index_version !== null && community.index_version !== undefined
                      ? `, index version ${community.index_version}`
                      : ""}
                  </span>
                </li>
              ))}
            </ul>
            <p className="m-0 mt-1 text-xs text-fg-subtle">
              Their summaries only chose where to look. The answer cites passages of the papers,
              never a summary.
            </p>
          </dd>
        </div>
      ) : null}
    </>
  );
}

const disclosure =
  "group rounded-lg border border-border bg-surface [&[open]>summary]:border-b [&[open]>summary]:border-border";
const summaryClass =
  "flex cursor-pointer list-none items-center gap-2 px-4 py-3 text-[0.8125rem] font-semibold text-fg select-none hover:bg-surface-2/60 [&::-webkit-details-marker]:hidden [&_svg]:size-4 [&_svg]:text-fg-subtle";

function Coverage({ workspaceId, answer }: { workspaceId: string; answer: Answer }) {
  const coverage = answer.coverage;
  return (
    <details className={disclosure}>
      <summary className={summaryClass}>
        <ScanSearch aria-hidden="true" />
        What was searched
      </summary>
      <div className="px-4 py-3">
        <dl className="m-0 grid grid-cols-[max-content_minmax(0,1fr)] gap-x-6 gap-y-2 text-[0.8125rem] [&_dd]:m-0 [&_dt]:text-fg-muted [&>div]:contents">
          <div>
            <dt>Papers in the project</dt>
            <dd>
              {coverage.papers_in_scope} ({coverage.papers_indexed} indexed for search)
            </dd>
          </div>
          <div>
            <dt>Retrieval</dt>
            <dd>
              {coverage.retrieval_mode}, {plural(coverage.passages_considered, "passage")}{" "}
              considered
            </dd>
          </div>
          <Paths workspaceId={workspaceId} answer={answer} />
          <div>
            <dt>Queries</dt>
            <dd>
              {coverage.queries.length > 0
                ? coverage.queries.map((query) => `“${query}”`).join(", ")
                : "the question as asked"}
            </dd>
          </div>
          <div>
            <dt>Corpus snapshot</dt>
            <dd className="font-mono text-xs break-all">{coverage.corpus_snapshot_id}</dd>
          </div>
        </dl>
        {coverage.limitations.length > 0 ? (
          <ul className="m-0 mt-3 grid gap-1 border-t border-border pt-3 pl-4 text-xs text-fg-muted">
            {coverage.limitations.map((limitation) => (
              <li key={limitation}>{limitation}</li>
            ))}
          </ul>
        ) : null}
      </div>
    </details>
  );
}

interface AnswerViewProps {
  workspaceId: string;
  run: ResearchRun;
  projectName?: string;
  /** Show a link to the run's own page (not needed on that page). */
  linkToRun?: boolean;
}

/**
 * An answer with every statement tied to its numbered sources, the statements that were
 * left out and why, and what was searched (product requirements, C1 to C6).
 */
export function AnswerView({ workspaceId, run, projectName, linkToRun = false }: AnswerViewProps) {
  const actions = (
    <div className="ml-auto flex flex-wrap items-center gap-2">
      {linkToRun ? (
        <Button asChild variant="ghost" size="sm">
          <Link to={paths.run(workspaceId, run.project_id, run.id)}>
            <Link2 />
            Permanent link
          </Link>
        </Button>
      ) : null}
      <Button
        size="sm"
        onClick={() =>
          downloadText(
            `${fileStem(run.question)}.md`,
            answerToMarkdown(run, projectName),
            "text/markdown",
          )
        }
      >
        <Download />
        Export as Markdown
      </Button>
    </div>
  );

  if (run.status === "running") {
    return (
      <Notice tone="info" title="Still running">
        This question was asked {formatDate(run.created_at)} and has not finished yet.
      </Notice>
    );
  }
  if (!run.answer) {
    return (
      <Notice tone="error" title="No answer was produced">
        {run.error
          ? `${humanize(run.error.failure_class)}: ${run.error.message}`
          : "The run ended without an answer."}
      </Notice>
    );
  }
  const answer = run.answer;
  const status = STATUS[answer.status];
  const results = statedResults(answer);
  return (
    <article className="grid gap-5" aria-label="Answer">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <StatusBadge tone={status.tone}>{status.label}</StatusBadge>
        <span className="inline-flex items-center gap-1.5 text-xs text-fg-subtle">
          <Clock aria-hidden="true" className="size-3.5" />
          {formatDate(run.finished_at ?? run.created_at)}
        </span>
        {answer.citations.length > 0 ? (
          <span className="text-xs text-fg-subtle">
            {plural(answer.citations.length, "source")}
          </span>
        ) : null}
        {actions}
      </div>
      {answer.note ? (
        <Notice tone={answer.status === "answered" ? "info" : "warning"} title={NOTE_TITLE}>
          {answer.note}
        </Notice>
      ) : null}
      {answer.statements.length > 0 ? (
        <div className="max-w-[80ch] text-[0.9375rem] leading-7 text-fg">
          {answer.statements.map((statement) => (
            <p key={statement.ordinal} className="m-0 mb-3 last:mb-0">
              {statement.text}
              {statement.citations.map((number) => (
                <a
                  key={number}
                  href={`#${anchor(run.id, number)}`}
                  className="ml-0.5 rounded bg-accent-soft px-1 align-super text-[0.6875rem] leading-none font-semibold text-accent-soft-fg no-underline hover:bg-accent hover:text-accent-fg hover:no-underline"
                  aria-label={`Source ${number}`}
                >
                  [{number}]
                </a>
              ))}
              <StatementResults runId={run.id} statement={statement} results={results} />
            </p>
          ))}
        </div>
      ) : (
        <p className="m-0 text-fg-muted">
          No statement could be supported by the passages that were found.
        </p>
      )}
      {answer.comparisons.length > 0 ? (
        <ReportedResults
          workspaceId={workspaceId}
          runId={run.id}
          projectId={run.project_id}
          comparisons={answer.comparisons}
        />
      ) : null}
      {answer.citations.length > 0 ? (
        <SourceList workspaceId={workspaceId} run={run} citations={answer.citations} />
      ) : null}
      <CounterEvidenceSection
        workspaceId={workspaceId}
        run={run}
        counter={answer.counterevidence}
      />
      <div className="grid gap-3 border-t border-border pt-5">
        {answer.unsupported.length > 0 ? (
          <details className={disclosure}>
            <summary className={summaryClass}>
              <ListX aria-hidden="true" />
              Left out: {plural(answer.unsupported.length, "statement")} that could not be
              established
            </summary>
            <ul className="m-0 grid list-none gap-2 p-3">
              {answer.unsupported.map((item, index) => (
                <li key={index} className="rounded-lg bg-surface-2/60 px-3.5 py-2.5">
                  <p className="m-0 text-[0.8125rem] text-fg">{item.text}</p>
                  <p className="m-0 mt-1 text-xs text-fg-muted">
                    Left out because{" "}
                    {item.reasons.length > 0
                      ? item.reasons.map(reasonText).join("; ")
                      : "it was not supported"}
                    .
                  </p>
                  {item.quotes.length > 0 ? (
                    <p className="m-0 mt-1 text-xs text-fg-subtle">
                      Quoted: {item.quotes.map((quote) => `“${quote}”`).join(", ")}
                    </p>
                  ) : null}
                </li>
              ))}
            </ul>
          </details>
        ) : null}
        <Coverage workspaceId={workspaceId} answer={answer} />
      </div>
    </article>
  );
}
