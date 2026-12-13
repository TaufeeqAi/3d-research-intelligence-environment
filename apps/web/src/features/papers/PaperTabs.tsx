import type {
  ClaimSummary,
  PaperVersion,
  Relationship,
  ResearchQuestion,
  Result,
} from "@research/api-client";
import { EmptyState } from "@research/ui";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";

import { IngestionBadge, ReviewBadge } from "../../components/Badges";
import { EvidenceLinks } from "../../components/EvidenceLink";
import { QueryState } from "../../components/QueryState";
import { ReviewGroups } from "../../components/ReviewGroups";
import { unwrap } from "../../lib/api";
import {
  BASIS,
  CLAIM_TYPE,
  conditionText,
  formatDate,
  humanize,
  jobError,
  predicateLabel,
} from "../../lib/format";
import { paths } from "../../routes";
import { useApi } from "../../session";

interface VersionTabProps {
  workspaceId: string;
  versionId: string;
}

function reviewLink(workspaceId: string) {
  return <Link to={paths.review(workspaceId)}>Open the review queue</Link>;
}

/** Where a relationship end leads: an entity or paper page, or nowhere. */
function refPath(workspaceId: string, type: string, id: string): string | null {
  if (type === "entity") return paths.entity(workspaceId, id);
  if (type === "paper") return paths.paper(workspaceId, id);
  return null;
}

export function RefName({
  workspaceId,
  type,
  id,
  label,
}: {
  workspaceId: string;
  type: string;
  id: string;
  label: string | null;
}) {
  const text = label ?? `${humanize(type)} ${id.slice(0, 8)}`;
  const to = refPath(workspaceId, type, id);
  return to ? <Link to={to}>{text}</Link> : <span>{text}</span>;
}

// ------------------------------------------------------------------------ overview
export function OverviewTab({
  workspaceId,
  versionId,
  versions,
}: VersionTabProps & { paperId: string; versions: PaperVersion[] }) {
  const api = useApi();
  const path = { workspace_id: workspaceId, version_id: versionId };
  const jobs = useQuery({
    queryKey: ["w", workspaceId, "jobs", "version", versionId],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/ingestion-jobs", {
          params: { path: { workspace_id: workspaceId }, query: { paper_version_id: versionId } },
        }),
      ),
  });
  const parses = useQuery({
    queryKey: ["w", workspaceId, "version", versionId, "parse-runs"],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/paper-versions/{version_id}/parse-runs", {
          params: { path },
        }),
      ),
  });
  const extractions = useQuery({
    queryKey: ["w", workspaceId, "version", versionId, "extraction-runs"],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/paper-versions/{version_id}/extraction-runs", {
          params: { path },
        }),
      ),
  });

  return (
    <div className="grid-2">
      <section className="section" aria-labelledby="versions-heading">
        <h2 id="versions-heading">Versions</h2>
        <ul className="item-list">
          {versions.map((version) => (
            <li key={version.id} className="item">
              <p className="item__title">
                {version.version_label}{" "}
                {version.id === versionId ? <span className="tag">shown</span> : null}
              </p>
              <p className="muted small">
                {humanize(version.version_kind)} · {humanize(version.source)} · added{" "}
                {formatDate(version.created_at)}
              </p>
              <p className="muted small mono" title="SHA-256 of the file">
                {version.content_hash.slice(0, 16)}…
              </p>
            </li>
          ))}
        </ul>
      </section>
      <section className="section" aria-labelledby="ingestion-heading">
        <h2 id="ingestion-heading">Ingestion of this version</h2>
        <QueryState query={jobs} what="ingestion history">
          {({ items }) =>
            items.length === 0 ? (
              <p className="muted">Never ingested.</p>
            ) : (
              <ul className="item-list">
                {items.map((job) => (
                  <li key={job.id} className="item">
                    <p className="item__title">
                      <IngestionBadge state={job.state} />
                    </p>
                    <p className="muted small">
                      Started {formatDate(job.created_at)} · attempt {job.attempt_count}
                      {job.failed_stage ? ` · failed at ${job.failed_stage.toLowerCase()}` : ""}
                    </p>
                    {jobError(job) ? <p className="small text-error">{jobError(job)}</p> : null}
                  </li>
                ))}
              </ul>
            )
          }
        </QueryState>
      </section>
      <section className="section" aria-labelledby="parse-heading">
        <h2 id="parse-heading">Parsing</h2>
        <QueryState query={parses} what="parse runs">
          {({ items }) =>
            items.length === 0 ? (
              <p className="muted">Not parsed yet.</p>
            ) : (
              <ul className="item-list">
                {items.map((run) => (
                  <li key={run.id} className="item">
                    <p className="item__title">
                      {run.parser_name} {run.parser_version}
                    </p>
                    <p className="muted small">
                      {humanize(run.status)} · {run.page_count ?? "?"} pages ·{" "}
                      {formatDate(run.created_at)}
                    </p>
                  </li>
                ))}
              </ul>
            )
          }
        </QueryState>
      </section>
      <section className="section" aria-labelledby="extraction-heading">
        <h2 id="extraction-heading">Extraction runs</h2>
        <QueryState query={extractions} what="extraction runs">
          {({ items }) =>
            items.length === 0 ? (
              <p className="muted">Nothing extracted yet.</p>
            ) : (
              <ul className="item-list">
                {items.map((run) => (
                  <li key={run.id} className="item">
                    <p className="item__title">
                      {run.provider} · {run.model_name}
                      {run.model_version ? ` ${run.model_version}` : ""}
                    </p>
                    <p className="muted small">
                      Prompt {run.prompt_name} {run.prompt_version} · schema {run.schema_name}{" "}
                      {run.schema_version} · {humanize(run.status)}
                    </p>
                  </li>
                ))}
              </ul>
            )
          }
        </QueryState>
      </section>
    </div>
  );
}

// -------------------------------------------------------------------------- claims
export function ClaimsTab({ workspaceId, versionId }: VersionTabProps) {
  const api = useApi();
  const claims = useQuery({
    queryKey: ["w", workspaceId, "claims", "version", versionId],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/claims", {
          params: {
            path: { workspace_id: workspaceId },
            query: { paper_version_id: versionId, limit: 200 },
          },
        }),
      ),
  });

  return (
    <QueryState query={claims} what="claims">
      {({ items }) => {
        if (items.length === 0) return <EmptyState title="No claims extracted from this version" />;
        const byType = new Map<string, ClaimSummary[]>();
        for (const claim of items)
          byType.set(claim.claim_type, [...(byType.get(claim.claim_type) ?? []), claim]);
        return (
          <div className="stack">
            {[...byType.entries()].map(([type, group]) => (
              <section key={type} className="section" aria-labelledby={`claims-${type}`}>
                <h2 id={`claims-${type}`}>{CLAIM_TYPE[type] ?? humanize(type)}</h2>
                <ReviewGroups
                  items={group}
                  status={(claim) => claim.review_status}
                  noun="claims"
                  reviewLink={reviewLink(workspaceId)}
                  render={(claim) => (
                    <li key={claim.id} className="item">
                      <p className="item__title">{claim.proposition}</p>
                      <p className="item__meta">
                        <ReviewBadge status={claim.review_status} />
                        <span className="muted small">{humanize(claim.epistemic_status)}</span>
                        {claim.qualifiers.length > 0 ? (
                          <span className="muted small">
                            Qualified: {claim.qualifiers.join("; ")}
                          </span>
                        ) : null}
                        <Link
                          className="evidence-link"
                          to={paths.reader(workspaceId, versionId, { claim: claim.id })}
                        >
                          Open in PDF
                        </Link>
                      </p>
                    </li>
                  )}
                />
              </section>
            ))}
          </div>
        );
      }}
    </QueryState>
  );
}

// ------------------------------------------------------------------------- results
export function ResultsTab({ workspaceId, versionId }: VersionTabProps) {
  const api = useApi();
  const results = useQuery({
    queryKey: ["w", workspaceId, "version", versionId, "results"],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/paper-versions/{version_id}/results", {
          params: { path: { workspace_id: workspaceId, version_id: versionId } },
        }),
      ),
  });

  return (
    <QueryState query={results} what="results">
      {({ items }) =>
        items.length === 0 ? (
          <EmptyState title="No results extracted from this version" />
        ) : (
          <section className="section" aria-label="Reported results">
            <ReviewGroups
              items={items}
              status={(result) => result.review_status}
              noun="results"
              render={(result) => (
                <ResultItem key={result.id} workspaceId={workspaceId} result={result} />
              )}
            />
          </section>
        )
      }
    </QueryState>
  );
}

function ResultItem({ workspaceId, result }: { workspaceId: string; result: Result }) {
  return (
    <li className="item">
      <p className="item__title">
        {result.subject?.canonical_name ?? "Unnamed method"}:{" "}
        {result.metric?.canonical_name ?? "metric"}{" "}
        <strong>
          {result.value_text}
          {result.unit ? ` ${result.unit}` : ""}
        </strong>
      </p>
      <p className="item__meta">
        <ReviewBadge status={result.review_status} />
        <span className="muted small">
          {result.experiment.label}
          {result.value_origin === "copied_from_cited_work" ? " · copied from a cited paper" : ""}
          {result.value_matches_evidence === false
            ? " · the number does not match its evidence"
            : ""}
        </span>
        <EvidenceLinks
          workspaceId={workspaceId}
          versionId={result.paper_version_id}
          spanIds={result.evidence.map((link) => link.evidence_span_id)}
        />
      </p>
      {result.experiment.conditions.length > 0 ? (
        <dl className="conditions">
          {result.experiment.conditions.map((condition) => (
            <div key={condition.key}>
              <dt>{humanize(condition.key)}</dt>
              <dd>{conditionText(condition)}</dd>
            </div>
          ))}
        </dl>
      ) : null}
    </li>
  );
}

// ---------------------------------------------------------------- research questions
export function QuestionsTab({ workspaceId, versionId }: VersionTabProps) {
  const api = useApi();
  const questions = useQuery({
    queryKey: ["w", workspaceId, "version", versionId, "questions"],
    queryFn: () =>
      unwrap(
        api.GET(
          "/api/v1/workspaces/{workspace_id}/paper-versions/{version_id}/research-questions",
          {
            params: { path: { workspace_id: workspaceId, version_id: versionId } },
          },
        ),
      ),
  });

  return (
    <QueryState query={questions} what="research questions">
      {({ items }) =>
        items.length === 0 ? (
          <EmptyState title="No research questions extracted from this version" />
        ) : (
          <section className="section" aria-label="Research questions">
            <ReviewGroups<ResearchQuestion>
              items={items}
              status={(question) => question.review_status}
              noun="research questions"
              render={(question) => (
                <li key={question.id} className="item">
                  <p className="item__title">{question.question_text}</p>
                  <p className="item__meta">
                    <ReviewBadge status={question.review_status} />
                    <span className="muted small">{humanize(question.question_kind)}</span>
                    <EvidenceLinks
                      workspaceId={workspaceId}
                      versionId={question.paper_version_id}
                      spanIds={question.evidence.map((link) => link.evidence_span_id)}
                    />
                  </p>
                </li>
              )}
            />
          </section>
        )
      }
    </QueryState>
  );
}

// ------------------------------------------------------------------- relationships
export function RelationshipItem({
  workspaceId,
  item,
}: {
  workspaceId: string;
  item: Relationship;
}) {
  return (
    <li className="item">
      <p className="item__title">
        <RefName
          workspaceId={workspaceId}
          type={item.subject_type}
          id={item.subject_id}
          label={item.subject_label}
        />{" "}
        <span className="predicate">{predicateLabel(item.predicate)}</span>{" "}
        <RefName
          workspaceId={workspaceId}
          type={item.object_type}
          id={item.object_id}
          label={item.object_label}
        />
      </p>
      <p className="item__meta">
        <ReviewBadge status={item.review_status} />
        <span className="muted small">
          {BASIS[item.basis] ?? item.basis}
          {item.inference_rule ? ` (${item.inference_rule})` : ""}
        </span>
        {item.evidence.length > 0 ? (
          <EvidenceLinks
            workspaceId={workspaceId}
            versionId={item.paper_version_id}
            spanIds={item.evidence.map((link) => link.evidence_span_id)}
          />
        ) : null}
      </p>
    </li>
  );
}

export function RelationshipsTab({ workspaceId, versionId }: VersionTabProps) {
  const api = useApi();
  const relationships = useQuery({
    queryKey: ["w", workspaceId, "version", versionId, "relationships"],
    queryFn: () =>
      unwrap(
        api.GET(
          "/api/v1/workspaces/{workspace_id}/paper-versions/{paper_version_id}/relationships",
          {
            params: { path: { workspace_id: workspaceId, paper_version_id: versionId } },
          },
        ),
      ),
  });

  return (
    <QueryState query={relationships} what="relationships">
      {({ items }) => {
        if (items.length === 0)
          return <EmptyState title="No relationships read from this version" />;
        const byPredicate = new Map<string, Relationship[]>();
        for (const item of items)
          byPredicate.set(item.predicate, [...(byPredicate.get(item.predicate) ?? []), item]);
        return (
          <div className="stack">
            {[...byPredicate.entries()].map(([predicate, group]) => (
              <section key={predicate} className="section" aria-labelledby={`rel-${predicate}`}>
                <h2 id={`rel-${predicate}`} className="capitalize">
                  {predicateLabel(predicate)}
                </h2>
                <ReviewGroups
                  items={group}
                  status={(item) => item.review_status}
                  noun="relationships"
                  reviewLink={reviewLink(workspaceId)}
                  render={(item) => (
                    <RelationshipItem key={item.id} workspaceId={workspaceId} item={item} />
                  )}
                />
              </section>
            ))}
          </div>
        );
      }}
    </QueryState>
  );
}

// ----------------------------------------------------------------------- citations
export function CitationsTab({
  workspaceId,
  paperId,
  versionId,
}: VersionTabProps & { paperId: string }) {
  const api = useApi();
  const citations = useQuery({
    queryKey: ["w", workspaceId, "version", versionId, "citations"],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/paper-versions/{paper_version_id}/citations", {
          params: { path: { workspace_id: workspaceId, paper_version_id: versionId } },
        }),
      ),
  });
  const citedBy = useQuery({
    queryKey: ["w", workspaceId, "paper", paperId, "cited-by"],
    retry: false,
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/papers/{paper_id}/citation-graph", {
          params: {
            path: { workspace_id: workspaceId, paper_id: paperId },
            query: { direction: "cited_by", depth: 1 },
          },
        }),
      ),
  });
  const citingPapers = (citedBy.data?.nodes ?? []).filter(
    (node) => node.node_type === "paper" && node.canonical_id !== paperId,
  );

  return (
    <div className="stack">
      <section className="section" aria-labelledby="cited-by-heading">
        <h2 id="cited-by-heading">Cited by papers in this workspace</h2>
        {citedBy.isError ? (
          <p className="muted">The knowledge graph has not been built for this workspace yet.</p>
        ) : citingPapers.length === 0 ? (
          <p className="muted">
            {citedBy.isPending ? "Loading…" : "No paper in this workspace cites it."}
          </p>
        ) : (
          <ul className="item-list">
            {citingPapers.map((node) => (
              <li key={node.id} className="item">
                <Link to={paths.paper(workspaceId, node.canonical_id)}>{node.label}</Link>
              </li>
            ))}
          </ul>
        )}
      </section>
      <section className="section" aria-labelledby="references-heading">
        <h2 id="references-heading">References</h2>
        <QueryState query={citations} what="references">
          {({ items }) =>
            items.length === 0 ? (
              <p className="muted">No reference list was read from this version.</p>
            ) : (
              <ol className="references">
                {items.map((citation) => (
                  <li key={citation.id} className="item">
                    <p className="item__title">
                      {citation.label ? <span className="muted">{citation.label} </span> : null}
                      {citation.raw_reference_text}
                    </p>
                    <p className="item__meta">
                      {citation.resolved_paper_id ? (
                        <Link to={paths.paper(workspaceId, citation.resolved_paper_id)}>
                          In this workspace
                        </Link>
                      ) : (
                        <span className="muted small">Not in this workspace</span>
                      )}
                      <span className="muted small">
                        Cited in {citation.mention_span_ids.length} sentence
                        {citation.mention_span_ids.length === 1 ? "" : "s"}
                      </span>
                      {citation.mention_span_ids.length > 0 ? (
                        <EvidenceLinks
                          workspaceId={workspaceId}
                          versionId={versionId}
                          spanIds={citation.mention_span_ids.slice(0, 5)}
                        />
                      ) : null}
                    </p>
                  </li>
                ))}
              </ol>
            )
          }
        </QueryState>
      </section>
    </div>
  );
}
