import type {
  Answer,
  AnswerCitation,
  AnswerStatement,
  ComparedResult,
  CounterEvidence,
  CounterFinding,
  ResearchRun,
} from "@research/api-client";
import { Notice, StatusBadge, type StatusTone } from "@research/ui";
import { Link } from "react-router";

import { RetractionTag } from "../../components/Badges";
import { EvidenceLink } from "../../components/EvidenceLink";
import {
  answerToMarkdown,
  counterJudgeText,
  downloadText,
  fileStem,
  NONE_FOUND,
} from "../../lib/export";
import { RETRIEVAL_PATH, VERIFICATION, formatDate, humanize, plural } from "../../lib/format";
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
    <section aria-labelledby={`sources-${run.id}`} className="section">
      <h3 id={`sources-${run.id}`}>Sources</h3>
      <ol className="sources">
        {citations.map((citation) => (
          <li
            key={citation.number}
            id={anchor(run.id, citation.number)}
            className="source"
            value={citation.number}
          >
            <div className="source__head">
              <Link
                to={paths.paper(workspaceId, citation.paper_id, {
                  version: citation.paper_version_id,
                })}
              >
                {citation.paper_title}
              </Link>
              <RetractionTag status={citation.retraction_status} />
              <span className="muted small">
                {" "}
                · {citation.version_label}
                {citation.section ? ` · ${citation.section}` : ""} · {pages(citation)}
              </span>
            </div>
            <blockquote className="source__passage">
              {citation.display_text || citation.exact_text}
            </blockquote>
            <div className="source__foot">
              <span className="muted small">
                {VERIFICATION[citation.verification_status] ??
                  humanize(citation.verification_status)}
              </span>
              <EvidenceLink
                workspaceId={workspaceId}
                spanId={citation.span_id}
                versionId={citation.paper_version_id}
              />
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}

const RELATION: Record<CounterFinding["relation"], string> = {
  contradicts: "May contradict",
  qualifies: "Qualifies",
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
  const heading = `counter-${run.id}`;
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
      <p className="muted">
        Not searched{counter.reason ? `: ${counter.reason}` : ""}. This answer has not been checked
        against what speaks against it.
      </p>
    );
  } else if (counter.status === "nothing_to_search") {
    body = (
      <p className="muted">No statement was supported, so no counter-evidence was searched for.</p>
    );
  } else {
    body = (
      <>
        {counter.summary ? <p className="no-margin">{counter.summary}</p> : null}
        <p className="muted small">
          {counter.scope}
          {counter.judge ? ` Judged by ${counterJudgeText(counter.judge)}.` : ""}
        </p>
        <ul className="item-list">
          {counter.searches.map((search) => (
            <li key={search.key} className="item">
              <p className="no-margin">
                <span className="muted small">Against: </span>
                {search.statement}
              </p>
              {search.findings.length === 0 ? (
                <p className="muted small no-margin">{search.note ?? NONE_FOUND}</p>
              ) : (
                <ul className="evidence-list">
                  {search.findings.map((finding) => (
                    <li key={finding.span_id} className="evidence-card">
                      <p className="no-margin">
                        <span className="tag tag--warning">{RELATION[finding.relation]}</span>{" "}
                        {finding.reason}
                      </p>
                      <blockquote className="source__passage">
                        {finding.display_text || finding.exact_text}
                      </blockquote>
                      <div className="source__foot">
                        <span className="muted small">
                          <Link
                            to={paths.paper(workspaceId, finding.paper_id, {
                              version: finding.paper_version_id,
                            })}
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
                <p className="muted small no-margin">
                  {plural(search.unlocated, "passage")} the judge named could not be found in the
                  papers and {search.unlocated === 1 ? "is" : "are"} not shown.
                </p>
              ) : null}
            </li>
          ))}
        </ul>
      </>
    );
  }
  return (
    <section aria-labelledby={heading} className="section">
      <h3 id={heading}>Counter-evidence</h3>
      {body}
    </section>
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
    <span className="statement__results">
      {stated.map(({ metric, row }) => (
        <a
          key={row.result_id}
          href={`#${resultAnchor(runId, row.result_id)}`}
          className="result-chip"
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
          <ul className="path-reasons">
            {used.map((path) => (
              <li key={path}>
                {RETRIEVAL_PATH[path]}
                {path !== "text" && reasons[path] ? (
                  <span className="muted small"> — {reasons[path]}</span>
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
            <ul className="path-reasons">
              {communities.map((community) => (
                <li key={`${community.path}-${community.id}`}>
                  <Link to={paths.theme(workspaceId, community.id)}>{community.title}</Link>
                  <span className="muted small">
                    {" "}
                    · {RETRIEVAL_PATH[community.path]}
                    {community.index_version !== null && community.index_version !== undefined
                      ? `, index version ${community.index_version}`
                      : ""}
                  </span>
                </li>
              ))}
            </ul>
            <p className="muted small no-margin">
              Their summaries only chose where to look. The answer cites passages of the papers,
              never a summary.
            </p>
          </dd>
        </div>
      ) : null}
    </>
  );
}

function Coverage({ workspaceId, answer }: { workspaceId: string; answer: Answer }) {
  const coverage = answer.coverage;
  return (
    <details className="coverage">
      <summary>What was searched</summary>
      <dl className="conditions">
        <div>
          <dt>Papers in the project</dt>
          <dd>
            {coverage.papers_in_scope} ({coverage.papers_indexed} indexed for search)
          </dd>
        </div>
        <div>
          <dt>Retrieval</dt>
          <dd>
            {coverage.retrieval_mode}, {plural(coverage.passages_considered, "passage")} considered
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
          <dd className="mono small">{coverage.corpus_snapshot_id}</dd>
        </div>
      </dl>
      {coverage.limitations.length > 0 ? (
        <ul className="limitations">
          {coverage.limitations.map((limitation) => (
            <li key={limitation}>{limitation}</li>
          ))}
        </ul>
      ) : null}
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
    <div className="actions">
      {linkToRun ? (
        <Link to={paths.run(workspaceId, run.project_id, run.id)}>Permanent link</Link>
      ) : null}
      <button
        type="button"
        className="button"
        onClick={() =>
          downloadText(
            `${fileStem(run.question)}.md`,
            answerToMarkdown(run, projectName),
            "text/markdown",
          )
        }
      >
        Export as Markdown
      </button>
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
    <article className="answer" aria-label="Answer">
      <div className="answer__head">
        <StatusBadge tone={status.tone}>{status.label}</StatusBadge>
        <span className="muted small">{formatDate(run.finished_at ?? run.created_at)}</span>
        {actions}
      </div>
      {answer.note ? (
        <Notice tone={answer.status === "answered" ? "info" : "warning"}>{answer.note}</Notice>
      ) : null}
      {answer.statements.length > 0 ? (
        <div className="answer__body">
          {answer.statements.map((statement) => (
            <p key={statement.ordinal} className="statement">
              {statement.text}
              {statement.citations.map((number) => (
                <a
                  key={number}
                  href={`#${anchor(run.id, number)}`}
                  className="cite"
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
        <p className="muted">No statement could be supported by the passages that were found.</p>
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
      {answer.unsupported.length > 0 ? (
        <details className="unsupported">
          <summary>
            Left out: {plural(answer.unsupported.length, "statement")} that could not be established
          </summary>
          <ul className="item-list">
            {answer.unsupported.map((item, index) => (
              <li key={index} className="item">
                <p className="no-margin">{item.text}</p>
                <p className="muted small no-margin">
                  Left out because{" "}
                  {item.reasons.length > 0
                    ? item.reasons.map(reasonText).join("; ")
                    : "it was not supported"}
                  .
                </p>
                {item.quotes.length > 0 ? (
                  <p className="muted small no-margin">
                    Quoted: {item.quotes.map((quote) => `“${quote}”`).join(", ")}
                  </p>
                ) : null}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
      <Coverage workspaceId={workspaceId} answer={answer} />
    </article>
  );
}
