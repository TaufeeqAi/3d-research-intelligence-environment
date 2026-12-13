import type { ClaimSummary, Relationship, ReviewStatus } from "@research/api-client";
import { EmptyState, Notice } from "@research/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent, type ReactNode } from "react";
import { Link, useParams, useSearchParams } from "react-router";

import { ReviewBadge } from "../../components/Badges";
import { EvidenceLink } from "../../components/EvidenceLink";
import { PageHeader } from "../../components/PageHeader";
import { ActionError, QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { CLAIM_TYPE, humanize, plural, VERIFICATION } from "../../lib/format";
import { useCan, useVersionNames } from "../../lib/hooks";
import { paths } from "../../routes";
import { useApi } from "../../session";
import { RelationshipItem } from "../papers/PaperTabs";

const QUEUES: { status: ReviewStatus; label: string }[] = [
  { status: "proposed", label: "Waiting for review" },
  { status: "disputed", label: "Disputed" },
];

export function ReviewPage() {
  const { workspaceId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const can = useCan(workspaceId);
  const status = QUEUES.find((q) => q.status === params.get("status"))?.status ?? "proposed";

  return (
    <div className="stack">
      <PageHeader
        title="Review"
        description="Items extracted from papers that no person or check has accepted yet. A decision is recorded with your name and kept in the history."
        actions={
          <nav aria-label="Queue" className="chips">
            {QUEUES.map((queue) => (
              <button
                key={queue.status}
                type="button"
                className="chip"
                aria-pressed={queue.status === status}
                onClick={() => setParams({ status: queue.status })}
              >
                {queue.label}
              </button>
            ))}
          </nav>
        }
      />
      {!can("review") ? (
        <Notice>Your role can read this queue; deciding needs the reviewer role.</Notice>
      ) : null}
      <ClaimQueue workspaceId={workspaceId} status={status} canReview={can("review")} />
      <RelationshipQueue workspaceId={workspaceId} status={status} canReview={can("review")} />
      <p className="muted small">
        Results and research questions are accepted by the extraction checks; they cannot be
        reviewed here yet.
      </p>
    </div>
  );
}

interface QueueProps {
  workspaceId: string;
  status: ReviewStatus;
  canReview: boolean;
}

// -------------------------------------------------------------------------- claims
function ClaimQueue({ workspaceId, status, canReview }: QueueProps) {
  const api = useApi();
  const claims = useQuery({
    queryKey: ["w", workspaceId, "claims", "queue", status],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/claims", {
          params: {
            path: { workspace_id: workspaceId },
            query: { review_status: status, limit: 50 },
          },
        }),
      ),
  });
  const names = useVersionNames(
    workspaceId,
    (claims.data?.items ?? []).map((c) => c.paper_version_id),
  );

  return (
    <section className="section" aria-labelledby="claim-queue">
      <h2 id="claim-queue">Claims</h2>
      <QueryState query={claims} what="claims">
        {({ items }) =>
          items.length === 0 ? (
            <EmptyState title="No claims in this queue" />
          ) : (
            <ul className="item-list">
              {items.map((claim) => {
                const name = claim.paper_version_id
                  ? names.data?.get(claim.paper_version_id)
                  : undefined;
                return (
                  <ClaimCard
                    key={claim.id}
                    workspaceId={workspaceId}
                    claim={claim}
                    paper={
                      name ? (
                        <Link
                          to={paths.paper(workspaceId, name.paper_id, {
                            version: name.id,
                            tab: "claims",
                          })}
                        >
                          {name.paper_title}
                        </Link>
                      ) : null
                    }
                    canReview={canReview}
                  />
                );
              })}
            </ul>
          )
        }
      </QueryState>
    </section>
  );
}

function ClaimCard({
  workspaceId,
  claim,
  paper,
  canReview,
}: {
  workspaceId: string;
  claim: ClaimSummary;
  paper: ReactNode;
  canReview: boolean;
}) {
  const api = useApi();
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const path = { workspace_id: workspaceId, claim_id: claim.id };
  const detail = useQuery({
    queryKey: ["w", workspaceId, "claim", claim.id],
    enabled: open,
    queryFn: () =>
      unwrap(api.GET("/api/v1/workspaces/{workspace_id}/claims/{claim_id}", { params: { path } })),
  });
  const refresh = async () => {
    await queryClient.invalidateQueries({ queryKey: ["w", workspaceId, "claim", claim.id] });
    await queryClient.invalidateQueries({ queryKey: ["w", workspaceId, "claims"] });
  };
  const decide = useMutation({
    mutationFn: ({ linkId, confirmed }: { linkId: string; confirmed: boolean }) =>
      unwrap(
        api.POST(
          "/api/v1/workspaces/{workspace_id}/claims/{claim_id}/evidence/{link_id}/decision",
          {
            params: { path: { ...path, link_id: linkId } },
            body: { confirmed, note: null },
          },
        ),
      ),
    onSuccess: refresh,
  });
  const review = useMutation({
    mutationFn: ({ to, reason }: { to: ReviewStatus; reason: string | null }) =>
      unwrap(
        api.POST("/api/v1/workspaces/{workspace_id}/claims/{claim_id}/reviews", {
          params: { path },
          body: { to_status: to, reason },
        }),
      ),
    onSuccess: refresh,
  });

  return (
    <li className="item item--card">
      <p className="item__title">{claim.proposition}</p>
      <p className="item__meta">
        <ReviewBadge status={claim.review_status} />
        <span className="muted small">
          {CLAIM_TYPE[claim.claim_type] ?? humanize(claim.claim_type)}
        </span>
        {paper}
        {claim.paper_version_id ? (
          <Link
            className="evidence-link"
            to={paths.reader(workspaceId, claim.paper_version_id, { claim: claim.id })}
          >
            Open in PDF
          </Link>
        ) : null}
        <button
          type="button"
          className="button--quiet"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          {open ? "Hide evidence" : "Check evidence"}
        </button>
      </p>
      {open ? (
        <QueryState query={detail} what="claim">
          {(found) => (
            <div className="stack-sm">
              <ul className="evidence-list">
                {found.evidence.map((link, index) => (
                  <li key={link.id} className="evidence-card">
                    <p className="small">
                      Evidence {index + 1} · {humanize(link.evidence_role)} ·{" "}
                      {VERIFICATION[link.verification_status] ?? link.verification_status}
                    </p>
                    <p className="actions">
                      <EvidenceLink
                        workspaceId={workspaceId}
                        spanId={link.evidence_span_id}
                        versionId={claim.paper_version_id}
                      />
                      {canReview ? (
                        <>
                          <button
                            type="button"
                            disabled={decide.isPending}
                            onClick={() => decide.mutate({ linkId: link.id, confirmed: true })}
                          >
                            The span supports it
                          </button>
                          <button
                            type="button"
                            disabled={decide.isPending}
                            onClick={() => decide.mutate({ linkId: link.id, confirmed: false })}
                          >
                            It does not
                          </button>
                        </>
                      ) : null}
                    </p>
                  </li>
                ))}
              </ul>
              <ActionError error={decide.error} />
              {found.reviews.length > 0 ? (
                <p className="muted small">
                  History:{" "}
                  {found.reviews
                    .map(
                      (r) =>
                        `${humanize(r.from_status)} → ${humanize(r.to_status)}${r.reason ? ` (${r.reason})` : ""}`,
                    )
                    .join("; ")}
                </p>
              ) : null}
            </div>
          )}
        </QueryState>
      ) : null}
      {canReview ? (
        <Decision
          pending={review.isPending}
          onDecide={(to, reason) => review.mutate({ to, reason })}
          acceptHint="Accepting needs at least one confirmed evidence span."
        />
      ) : null}
      <ActionError error={review.error} />
    </li>
  );
}

// ------------------------------------------------------------------- relationships
function RelationshipQueue({ workspaceId, status, canReview }: QueueProps) {
  const api = useApi();
  const relationships = useQuery({
    queryKey: ["w", workspaceId, "relationships", "queue", status],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/relationships", {
          params: {
            path: { workspace_id: workspaceId },
            query: { review_status: status, limit: 50 },
          },
        }),
      ),
  });

  return (
    <section className="section" aria-labelledby="relationship-queue">
      <h2 id="relationship-queue">Relationships</h2>
      <QueryState query={relationships} what="relationships">
        {({ items }) =>
          items.length === 0 ? (
            <EmptyState title="No relationships in this queue" />
          ) : (
            <>
              <p className="muted small">
                {plural(items.length, "relationship")} shown, newest first.
              </p>
              <ul className="item-list">
                {items.map((item) => (
                  <RelationshipCard
                    key={item.id}
                    workspaceId={workspaceId}
                    item={item}
                    canReview={canReview}
                  />
                ))}
              </ul>
            </>
          )
        }
      </QueryState>
    </section>
  );
}

function RelationshipCard({
  workspaceId,
  item,
  canReview,
}: {
  workspaceId: string;
  item: Relationship;
  canReview: boolean;
}) {
  const api = useApi();
  const queryClient = useQueryClient();
  const review = useMutation({
    mutationFn: ({ to, reason }: { to: ReviewStatus; reason: string | null }) =>
      unwrap(
        api.POST("/api/v1/workspaces/{workspace_id}/relationships/{relationship_id}/review", {
          params: { path: { workspace_id: workspaceId, relationship_id: item.id } },
          body: { to_status: to, reason },
        }),
      ),
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: ["w", workspaceId, "relationships"] }),
  });

  return (
    <div className="item--card">
      <RelationshipItem workspaceId={workspaceId} item={item} />
      {canReview ? (
        <Decision
          pending={review.isPending}
          onDecide={(to, reason) => review.mutate({ to, reason })}
        />
      ) : null}
      <ActionError error={review.error} />
    </div>
  );
}

// ------------------------------------------------------------------------ decision
function Decision({
  pending,
  onDecide,
  acceptHint,
}: {
  pending: boolean;
  onDecide: (to: ReviewStatus, reason: string | null) => void;
  acceptHint?: string;
}) {
  const [asking, setAsking] = useState<ReviewStatus | null>(null);
  const [reason, setReason] = useState("");

  function submit(event: FormEvent) {
    event.preventDefault();
    if (asking && reason.trim()) {
      onDecide(asking, reason.trim());
      setAsking(null);
      setReason("");
    }
  }

  if (asking) {
    return (
      <form className="form form--inline" onSubmit={submit}>
        <label className="field">
          <span>Why is it {asking === "disputed" ? "disputed" : "rejected"}?</span>
          <input
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            required
            autoFocus
          />
        </label>
        <button type="submit" disabled={pending}>
          {asking === "disputed" ? "Dispute" : "Reject"}
        </button>
        <button type="button" className="button--quiet" onClick={() => setAsking(null)}>
          Cancel
        </button>
      </form>
    );
  }
  return (
    <div className="actions">
      <button
        type="button"
        className="button--primary"
        disabled={pending}
        onClick={() => onDecide("human_verified", null)}
        title={acceptHint}
      >
        Accept
      </button>
      <button type="button" disabled={pending} onClick={() => setAsking("disputed")}>
        Dispute
      </button>
      <button type="button" disabled={pending} onClick={() => setAsking("rejected")}>
        Reject
      </button>
    </div>
  );
}
