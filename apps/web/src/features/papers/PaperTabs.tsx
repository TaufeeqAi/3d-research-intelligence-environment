import type {
  ClaimSummary,
  PaperVersion,
  Relationship,
  ResearchQuestion,
  Result,
} from "@research/api-client";
import { Badge, EmptyState, Input, Panel, Spinner } from "@research/ui";
import { useQuery } from "@tanstack/react-query";
import {
  ArrowRight,
  BookMarked,
  FileSearch,
  FileText,
  Gauge,
  GitFork,
  Quote,
  Search,
  TriangleAlert,
} from "lucide-react";
import { useState, type ReactNode } from "react";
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
  plural,
  predicateLabel,
} from "../../lib/format";
import { paths } from "../../routes";
import { useApi } from "../../session";

interface VersionTabProps {
  workspaceId: string;
  versionId: string;
}

/** A record in a list of extracted items. */
const ITEM = "min-w-0 rounded-lg border border-border bg-surface px-4 py-3";
/** The row under a record's text: status, provenance and evidence. */
const META = "m-0 mt-2 flex flex-wrap items-center gap-x-3 gap-y-1.5";

function reviewLink(workspaceId: string) {
  return <Link to={paths.review(workspaceId)}>Open the review queue</Link>;
}

/** Where a relationship end leads: an entity or paper page, or nowhere. */
function refPath(workspaceId: string, type: string, id: string): string | null {
  if (type === "entity") return paths.entity(workspaceId, id);
  if (type === "paper") return paths.paper(workspaceId, id);
  return null;
}

const VERSION_SOURCE: Record<PaperVersion["source"], string> = {
  arxiv: "arXiv",
  publisher: "Publisher",
  user_upload: "Uploaded by a user",
  institutional_repository: "Institutional repository",
  other: "Other",
};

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
  return to ? (
    <Link to={to} className="font-medium">
      {text}
    </Link>
  ) : (
    <span className="font-medium">{text}</span>
  );
}

/** A labelled list of facts, one per row. */
function Facts({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="m-0 grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-1 text-[0.8125rem]">
      {rows.map(([term, value]) => (
        <div key={term} className="contents">
          <dt className="text-fg-subtle">{term}</dt>
          <dd className="m-0 min-w-0 text-fg">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

function Rows({ children }: { children: ReactNode }) {
  return <ul className="m-0 grid list-none gap-3 p-0">{children}</ul>;
}

function Muted({ children }: { children: ReactNode }) {
  return <p className="m-0 text-[0.8125rem] text-fg-muted">{children}</p>;
}

/** Narrows a long list by the words typed; the list itself stays as the API gave it. */
function useFilter<T>(items: readonly T[], text: (item: T) => string) {
  const [query, setQuery] = useState("");
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  const shown =
    words.length === 0
      ? items
      : items.filter((item) => {
          const haystack = text(item).toLowerCase();
          return words.every((word) => haystack.includes(word));
        });
  return { query, setQuery, shown };
}

function FilterBox({
  label,
  value,
  onChange,
  shown,
  total,
  noun,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  shown: number;
  total: number;
  noun: string;
}) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div className="relative w-full max-w-sm">
        <Search
          aria-hidden="true"
          className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-fg-subtle"
        />
        <Input
          type="search"
          aria-label={label}
          placeholder={label}
          value={value}
          onChange={(event) => onChange(event.target.value)}
          className="pl-8"
        />
      </div>
      <p className="m-0 text-xs text-fg-subtle" aria-live="polite">
        {shown === total ? plural(total, noun) : `${shown} of ${plural(total, noun)}`}
      </p>
    </div>
  );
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
    <div className="grid gap-6 lg:grid-cols-2">
      <Panel title="Versions" description="Each file of this paper that was uploaded.">
        <Rows>
          {versions.map((version) => (
            <li key={version.id} className={ITEM}>
              <p className="m-0 flex flex-wrap items-center gap-2 font-medium text-fg">
                {version.version_label}
                {version.id === versionId ? <Badge tone="accent">Shown</Badge> : null}
              </p>
              <div className="mt-2">
                <Facts
                  rows={[
                    ["Kind", <span className="capitalize">{humanize(version.version_kind)}</span>],
                    ["Source", VERSION_SOURCE[version.source]],
                    ["Added", formatDate(version.created_at)],
                    [
                      "SHA-256",
                      <span className="font-mono text-xs" title="SHA-256 of the file">
                        {version.content_hash.slice(0, 16)}…
                      </span>,
                    ],
                  ]}
                />
              </div>
            </li>
          ))}
        </Rows>
      </Panel>
      <Panel title="Ingestion of this version" description="Each run through the pipeline.">
        <QueryState query={jobs} what="ingestion history">
          {({ items }) =>
            items.length === 0 ? (
              <Muted>Never ingested.</Muted>
            ) : (
              <Rows>
                {items.map((job) => (
                  <li key={job.id} className={ITEM}>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <IngestionBadge state={job.state} />
                      <span className="text-xs text-fg-subtle">attempt {job.attempt_count}</span>
                    </div>
                    <p className="m-0 mt-1.5 text-[0.8125rem] text-fg-muted">
                      Started {formatDate(job.created_at)}
                      {job.failed_stage ? ` · failed at ${job.failed_stage.toLowerCase()}` : ""}
                    </p>
                    {jobError(job) ? (
                      <p className="m-0 mt-1.5 flex items-start gap-1.5 text-[0.8125rem] text-danger">
                        <TriangleAlert aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
                        {jobError(job)}
                      </p>
                    ) : null}
                  </li>
                ))}
              </Rows>
            )
          }
        </QueryState>
      </Panel>
      <Panel title="Parsing" description="How the PDF was read into sections and passages.">
        <QueryState query={parses} what="parse runs">
          {({ items }) =>
            items.length === 0 ? (
              <Muted>Not parsed yet.</Muted>
            ) : (
              <Rows>
                {items.map((run) => (
                  <li key={run.id} className={ITEM}>
                    <p className="m-0 font-medium text-fg">
                      {run.parser_name}{" "}
                      <span className="font-mono text-xs text-fg-subtle">{run.parser_version}</span>
                    </p>
                    <p className="m-0 mt-1 text-[0.8125rem] text-fg-muted">
                      <span className="capitalize">{humanize(run.status)}</span> ·{" "}
                      {run.page_count ?? "?"} pages · {formatDate(run.created_at)}
                    </p>
                  </li>
                ))}
              </Rows>
            )
          }
        </QueryState>
      </Panel>
      <Panel
        title="Extraction runs"
        description="The model or rules that read claims and results, with their versions."
      >
        <QueryState query={extractions} what="extraction runs">
          {({ items }) =>
            items.length === 0 ? (
              <Muted>Nothing extracted yet.</Muted>
            ) : (
              <Rows>
                {items.map((run) => (
                  <li key={run.id} className={ITEM}>
                    <p className="m-0 font-medium text-fg">
                      {run.provider} · {run.model_name}
                      {run.model_version ? ` ${run.model_version}` : ""}
                    </p>
                    <p className="m-0 mt-1 text-[0.8125rem] text-fg-muted">
                      Prompt {run.prompt_name} {run.prompt_version} · schema {run.schema_name}{" "}
                      {run.schema_version} ·{" "}
                      <span className="capitalize">{humanize(run.status)}</span>
                    </p>
                  </li>
                ))}
              </Rows>
            )
          }
        </QueryState>
      </Panel>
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
      {({ items }) =>
        items.length === 0 ? (
          <EmptyState title="No claims extracted from this version" icon={Quote}>
            <p>Claims appear here once the paper has been extracted.</p>
          </EmptyState>
        ) : (
          <ClaimGroups workspaceId={workspaceId} versionId={versionId} items={items} />
        )
      }
    </QueryState>
  );
}

function ClaimGroups({
  workspaceId,
  versionId,
  items,
}: VersionTabProps & { items: ClaimSummary[] }) {
  const { query, setQuery, shown } = useFilter(
    items,
    (claim) => `${claim.proposition} ${claim.qualifiers.join(" ")}`,
  );
  const byType = new Map<string, ClaimSummary[]>();
  for (const claim of shown)
    byType.set(claim.claim_type, [...(byType.get(claim.claim_type) ?? []), claim]);

  return (
    <div className="grid gap-6">
      <FilterBox
        label="Filter claims"
        value={query}
        onChange={setQuery}
        shown={shown.length}
        total={items.length}
        noun="claim"
      />
      {byType.size === 0 ? (
        <EmptyState title="No claim matches" icon={Search} compact>
          <p>Try fewer or different words.</p>
        </EmptyState>
      ) : null}
      {[...byType.entries()].map(([type, group]) => (
        <Panel
          key={type}
          title={CLAIM_TYPE[type] ?? humanize(type)}
          actions={<Badge tone="neutral">{plural(group.length, "claim")}</Badge>}
        >
          <ReviewGroups
            items={group}
            status={(claim) => claim.review_status}
            noun="claims"
            reviewLink={reviewLink(workspaceId)}
            render={(claim) => (
              <li key={claim.id} className={ITEM}>
                <p className="m-0 leading-relaxed text-fg">{claim.proposition}</p>
                <div className={META}>
                  <ReviewBadge status={claim.review_status} />
                  <span className="text-xs text-fg-subtle capitalize">
                    {humanize(claim.epistemic_status)}
                  </span>
                  {claim.qualifiers.length > 0 ? (
                    <span className="text-xs text-fg-muted">
                      Qualified: {claim.qualifiers.join("; ")}
                    </span>
                  ) : null}
                  <Link
                    className="inline-flex items-center gap-1 text-[0.8125rem] font-medium whitespace-nowrap"
                    to={paths.reader(workspaceId, versionId, { claim: claim.id })}
                  >
                    <FileSearch aria-hidden="true" className="size-3.5 shrink-0" />
                    Open in PDF
                  </Link>
                </div>
              </li>
            )}
          />
        </Panel>
      ))}
    </div>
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
          <EmptyState title="No results extracted from this version" icon={Gauge}>
            <p>Reported numbers appear here with the conditions they were measured under.</p>
          </EmptyState>
        ) : (
          <Panel
            title="Reported results"
            description="Each number as printed, with its experiment's conditions and the passage it came from."
          >
            <ReviewGroups
              items={items}
              status={(result) => result.review_status}
              noun="results"
              render={(result) => (
                <ResultItem key={result.id} workspaceId={workspaceId} result={result} />
              )}
            />
          </Panel>
        )
      }
    </QueryState>
  );
}

function ResultItem({ workspaceId, result }: { workspaceId: string; result: Result }) {
  return (
    <li className={ITEM}>
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <p className="m-0 min-w-0 text-fg">
          <span className="font-medium">{result.subject?.canonical_name ?? "Unnamed method"}</span>
          <span className="text-fg-subtle"> · </span>
          <span className="text-fg-muted">{result.metric?.canonical_name ?? "metric"}</span>
        </p>
        <p className="m-0 font-mono text-base font-semibold text-fg tabular-nums">
          {result.value_text}
          {result.unit ? ` ${result.unit}` : ""}
        </p>
      </div>
      <div className={META}>
        <ReviewBadge status={result.review_status} />
        <span className="text-xs text-fg-subtle">{result.experiment.label}</span>
        {result.value_origin === "copied_from_cited_work" ? (
          <Badge tone="info">Copied from a cited paper</Badge>
        ) : null}
        {result.value_matches_evidence === false ? (
          <Badge tone="warning">
            <TriangleAlert aria-hidden="true" />
            The number does not match its evidence
          </Badge>
        ) : null}
        <EvidenceLinks
          workspaceId={workspaceId}
          versionId={result.paper_version_id}
          spanIds={result.evidence.map((link) => link.evidence_span_id)}
        />
      </div>
      {result.experiment.conditions.length > 0 ? (
        <dl className="m-0 mt-3 flex flex-wrap gap-1.5">
          {result.experiment.conditions.map((condition) => (
            <div
              key={condition.key}
              className="inline-flex max-w-full items-center gap-1 rounded-md border border-border bg-surface-2 px-2 py-0.5 text-xs"
            >
              <dt className="text-fg-subtle capitalize">{humanize(condition.key)}</dt>
              <dd className="m-0 min-w-0 truncate text-fg">{conditionText(condition)}</dd>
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
          <EmptyState title="No research questions extracted from this version" icon={BookMarked}>
            <p>The questions a paper sets out to answer appear here once it has been extracted.</p>
          </EmptyState>
        ) : (
          <Panel title="Research questions" description="What the paper sets out to answer.">
            <ReviewGroups<ResearchQuestion>
              items={items}
              status={(question) => question.review_status}
              noun="research questions"
              render={(question) => (
                <li key={question.id} className={ITEM}>
                  <p className="m-0 leading-relaxed text-fg">{question.question_text}</p>
                  <div className={META}>
                    <ReviewBadge status={question.review_status} />
                    <span className="text-xs text-fg-subtle capitalize">
                      {humanize(question.question_kind)}
                    </span>
                    <EvidenceLinks
                      workspaceId={workspaceId}
                      versionId={question.paper_version_id}
                      spanIds={question.evidence.map((link) => link.evidence_span_id)}
                    />
                  </div>
                </li>
              )}
            />
          </Panel>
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
    <li className={ITEM}>
      <p className="m-0 flex flex-wrap items-center gap-x-2 gap-y-1 text-fg">
        <RefName
          workspaceId={workspaceId}
          type={item.subject_type}
          id={item.subject_id}
          label={item.subject_label}
        />
        <span className="inline-flex items-center gap-1 rounded-md bg-surface-2 px-1.5 py-0.5 text-xs text-fg-muted">
          <span className="italic">{predicateLabel(item.predicate)}</span>
          <ArrowRight aria-hidden="true" className="size-3" />
        </span>
        <RefName
          workspaceId={workspaceId}
          type={item.object_type}
          id={item.object_id}
          label={item.object_label}
        />
      </p>
      <div className={META}>
        <ReviewBadge status={item.review_status} />
        <span className="text-xs text-fg-subtle">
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
      </div>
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
          return (
            <EmptyState title="No relationships read from this version" icon={GitFork}>
              <p>Methods, datasets and metrics the paper uses appear here once it is extracted.</p>
            </EmptyState>
          );
        const byPredicate = new Map<string, Relationship[]>();
        for (const item of items)
          byPredicate.set(item.predicate, [...(byPredicate.get(item.predicate) ?? []), item]);
        return (
          <div className="grid gap-6">
            {[...byPredicate.entries()].map(([predicate, group]) => (
              <Panel
                key={predicate}
                title={<span className="first-letter:uppercase">{predicateLabel(predicate)}</span>}
                actions={<Badge tone="neutral">{group.length}</Badge>}
              >
                <ReviewGroups
                  items={group}
                  status={(item) => item.review_status}
                  noun="relationships"
                  reviewLink={reviewLink(workspaceId)}
                  render={(item) => (
                    <RelationshipItem key={item.id} workspaceId={workspaceId} item={item} />
                  )}
                />
              </Panel>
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
    <div className="grid gap-6">
      <Panel
        title="Cited by papers in this workspace"
        description="Papers in the library whose reference lists name this one."
      >
        {citedBy.isError ? (
          <Muted>The knowledge graph has not been built for this workspace yet.</Muted>
        ) : citedBy.isPending ? (
          <p className="m-0 flex items-center gap-2 text-[0.8125rem] text-fg-muted">
            <Spinner />
            Loading…
          </p>
        ) : citingPapers.length === 0 ? (
          <Muted>No paper in this workspace cites it.</Muted>
        ) : (
          <ul className="m-0 grid list-none gap-1 p-0">
            {citingPapers.map((node) => (
              <li key={node.id}>
                <Link
                  to={paths.paper(workspaceId, node.canonical_id)}
                  className="flex items-center gap-2.5 rounded-md px-2 py-1.5 text-fg hover:bg-surface-2 hover:no-underline"
                >
                  <FileText aria-hidden="true" className="size-4 shrink-0 text-fg-subtle" />
                  <span className="min-w-0 truncate">{node.label}</span>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </Panel>
      <QueryState query={citations} what="references">
        {({ items }) => (
          <Panel
            title="References"
            actions={
              items.length > 0 ? (
                <Badge tone="neutral">{plural(items.length, "entry", "entries")}</Badge>
              ) : null
            }
            description="The reference list read from this version, linked to papers in the library."
          >
            {items.length === 0 ? (
              <Muted>No reference list was read from this version.</Muted>
            ) : (
              <ol className="m-0 grid list-none gap-3 p-0">
                {items.map((citation) => (
                  <li key={citation.id} className={ITEM}>
                    <p className="m-0 text-[0.8125rem] leading-relaxed text-fg">
                      {citation.label ? (
                        <span className="mr-1.5 font-mono text-xs text-fg-subtle">
                          {citation.label}
                        </span>
                      ) : null}
                      {citation.raw_reference_text}
                    </p>
                    <div className={META}>
                      {citation.resolved_paper_id ? (
                        <Link
                          to={paths.paper(workspaceId, citation.resolved_paper_id)}
                          className="text-[0.8125rem] font-medium"
                        >
                          In this workspace
                        </Link>
                      ) : (
                        <Badge tone="outline">Not in this workspace</Badge>
                      )}
                      <span className="text-xs text-fg-subtle">
                        Cited in {plural(citation.mention_span_ids.length, "sentence")}
                      </span>
                      {citation.mention_span_ids.length > 0 ? (
                        <EvidenceLinks
                          workspaceId={workspaceId}
                          versionId={versionId}
                          spanIds={citation.mention_span_ids.slice(0, 5)}
                        />
                      ) : null}
                    </div>
                  </li>
                ))}
              </ol>
            )}
          </Panel>
        )}
      </QueryState>
    </div>
  );
}
