import type { ClaimSummary, Relationship, ReviewStatus } from "@research/api-client";
import { Badge, Button, cn, EmptyState, Field, Input, Notice, Panel, toast } from "@research/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Check,
  ChevronDown,
  CircleCheck,
  FileText,
  MessageSquareWarning,
  ThumbsDown,
  ThumbsUp,
  X,
} from "lucide-react";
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

const DECIDED: Partial<Record<ReviewStatus, string>> = {
  human_verified: "accepted",
  disputed: "disputed",
  rejected: "rejected",
};

const card =
  "rounded-xl border border-border bg-surface p-4 transition-colors hover:border-border-strong";

export function ReviewPage() {
  const { workspaceId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const can = useCan(workspaceId);
  const status = QUEUES.find((q) => q.status === params.get("status"))?.status ?? "proposed";

  return (
    <div className="grid gap-6">
      <PageHeader
        title="Review"
        description="Items extracted from papers that no person or check has accepted yet. A decision is recorded with your name and kept in the history."
        actions={
          <nav
            aria-label="Queue"
            className="inline-flex items-center gap-1 rounded-lg border border-border bg-surface-2 p-1"
          >
            {QUEUES.map((queue) => (
              <button
                key={queue.status}
                type="button"
                aria-pressed={queue.status === status}
                onClick={() => setParams({ status: queue.status })}
                className={cn(
                  "h-7 rounded-md px-3 text-[0.8125rem] font-medium text-fg-muted transition-colors hover:text-fg",
                  "aria-pressed:bg-surface aria-pressed:text-fg aria-pressed:shadow-xs aria-pressed:ring-1 aria-pressed:ring-border",
                )}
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
      <p className="m-0 text-xs text-fg-subtle">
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
  const count = claims.data?.items.length;

  return (
    <Panel
      title="Claims"
      description={
        count === undefined
          ? "Statements extracted from papers."
          : count === 0
            ? "Nothing in this queue."
            : `${plural(count, "claim")} shown, newest first. Check the evidence before deciding.`
      }
    >
      <QueryState query={claims} what="claims">
        {({ items }) =>
          items.length === 0 ? (
            <EmptyState title="No claims in this queue" icon={CircleCheck} compact>
              <p>Every claim here has been decided.</p>
            </EmptyState>
          ) : (
            <ul className="m-0 grid list-none gap-3 p-0">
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
                          className="inline-flex max-w-full items-center gap-1.5 text-fg-muted hover:text-accent"
                        >
                          <FileText aria-hidden="true" className="size-3.5 shrink-0" />
                          <span className="truncate">{name.paper_title}</span>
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
    </Panel>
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
    onSuccess: async (_review, { to }) => {
      toast.success(`Claim ${DECIDED[to] ?? humanize(to)}`);
      await refresh();
    },
  });

  return (
    <li className={card}>
      <p className="m-0 text-[0.9375rem] leading-relaxed font-medium text-fg">
        {claim.proposition}
      </p>
      <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-[0.8125rem]">
        <ReviewBadge status={claim.review_status} />
        <Badge tone="outline">{CLAIM_TYPE[claim.claim_type] ?? humanize(claim.claim_type)}</Badge>
        {paper}
        {claim.paper_version_id ? (
          <Link
            className="font-medium"
            to={paths.reader(workspaceId, claim.paper_version_id, { claim: claim.id })}
          >
            Open in PDF
          </Link>
        ) : null}
        <Button
          variant="ghost"
          size="sm"
          className="ml-auto"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          <ChevronDown className={cn("transition-transform", open && "rotate-180")} />
          {open ? "Hide evidence" : "Check evidence"}
        </Button>
      </div>
      {open ? (
        <div className="mt-3 border-t border-border pt-3">
          <QueryState query={detail} what="claim">
            {(found) => (
              <div className="grid gap-3">
                <ul className="m-0 grid list-none gap-2 p-0">
                  {found.evidence.map((link, index) => (
                    <li
                      key={link.id}
                      className="rounded-r-lg border-l-[3px] border-highlight-border bg-surface-2 px-3 py-2.5"
                    >
                      <p className="m-0 text-xs text-fg-muted">
                        Evidence {index + 1} · {humanize(link.evidence_role)} ·{" "}
                        {VERIFICATION[link.verification_status] ?? link.verification_status}
                      </p>
                      <div className="mt-2 flex flex-wrap items-center gap-2 text-[0.8125rem]">
                        <EvidenceLink
                          workspaceId={workspaceId}
                          spanId={link.evidence_span_id}
                          versionId={claim.paper_version_id}
                        />
                        {canReview ? (
                          <span className="ml-auto flex flex-wrap gap-2">
                            <Button
                              size="sm"
                              disabled={decide.isPending}
                              onClick={() => decide.mutate({ linkId: link.id, confirmed: true })}
                            >
                              <ThumbsUp />
                              The span supports it
                            </Button>
                            <Button
                              size="sm"
                              disabled={decide.isPending}
                              onClick={() => decide.mutate({ linkId: link.id, confirmed: false })}
                            >
                              <ThumbsDown />
                              It does not
                            </Button>
                          </span>
                        ) : null}
                      </div>
                    </li>
                  ))}
                </ul>
                <ActionError error={decide.error} />
                {found.reviews.length > 0 ? (
                  <p className="m-0 text-xs text-fg-muted">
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
        </div>
      ) : null}
      {canReview ? (
        <div className="mt-3 border-t border-border pt-3">
          <Decision
            pending={review.isPending}
            onDecide={(to, reason) => review.mutate({ to, reason })}
            acceptHint="Accepting needs at least one confirmed evidence span."
          />
        </div>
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
  const count = relationships.data?.items.length;

  return (
    <Panel
      title="Relationships"
      description={
        count === undefined
          ? "Links between papers, methods, datasets and results."
          : count === 0
            ? "Nothing in this queue."
            : `${plural(count, "relationship")} shown, newest first.`
      }
    >
      <QueryState query={relationships} what="relationships">
        {({ items }) =>
          items.length === 0 ? (
            <EmptyState title="No relationships in this queue" icon={CircleCheck} compact>
              <p>Every relationship here has been decided.</p>
            </EmptyState>
          ) : (
            <ul className="m-0 grid list-none gap-3 p-0">
              {items.map((item) => (
                <RelationshipCard
                  key={item.id}
                  workspaceId={workspaceId}
                  item={item}
                  canReview={canReview}
                />
              ))}
            </ul>
          )
        }
      </QueryState>
    </Panel>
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
    onSuccess: async (_review, { to }) => {
      toast.success(`Relationship ${DECIDED[to] ?? humanize(to)}`);
      await queryClient.invalidateQueries({ queryKey: ["w", workspaceId, "relationships"] });
    },
  });

  return (
    <li className={card}>
      {/* The relationship itself, shown as on the paper page but without its own frame. */}
      <ul className="m-0 list-none p-0 [&>li]:m-0 [&>li]:rounded-none [&>li]:border-0 [&>li]:bg-transparent [&>li]:p-0 [&>li]:shadow-none">
        <RelationshipItem workspaceId={workspaceId} item={item} />
      </ul>
      {canReview ? (
        <div className="mt-3 border-t border-border pt-3">
          <Decision
            pending={review.isPending}
            onDecide={(to, reason) => review.mutate({ to, reason })}
          />
        </div>
      ) : null}
      <ActionError error={review.error} />
    </li>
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
    const disputing = asking === "disputed";
    return (
      <form className="flex flex-wrap items-end gap-2" onSubmit={submit}>
        <Field
          label={`Why is it ${disputing ? "disputed" : "rejected"}?`}
          className="min-w-[16rem] flex-1"
        >
          <Input
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            required
            autoFocus
          />
        </Field>
        <Button
          type="submit"
          size="md"
          variant={disputing ? "secondary" : "danger"}
          disabled={pending || !reason.trim()}
        >
          {disputing ? <MessageSquareWarning /> : <X />}
          {disputing ? "Dispute" : "Reject"}
        </Button>
        <Button variant="ghost" onClick={() => setAsking(null)}>
          Cancel
        </Button>
      </form>
    );
  }
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Button
        size="sm"
        variant="primary"
        disabled={pending}
        onClick={() => onDecide("human_verified", null)}
        title={acceptHint}
      >
        <Check />
        Accept
      </Button>
      <Button size="sm" disabled={pending} onClick={() => setAsking("disputed")}>
        <MessageSquareWarning />
        Dispute
      </Button>
      <Button
        size="sm"
        variant="danger-outline"
        disabled={pending}
        onClick={() => setAsking("rejected")}
      >
        <X />
        Reject
      </Button>
      {acceptHint ? <span className="text-xs text-fg-subtle">{acceptHint}</span> : null}
    </div>
  );
}
