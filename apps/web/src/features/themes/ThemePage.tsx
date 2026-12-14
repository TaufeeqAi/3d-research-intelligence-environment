import type { CommunityDetail, CommunityMember } from "@research/api-client";
import {
  Badge,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  Notice,
  Panel,
  StatusBadge,
} from "@research/ui";
import { useQuery } from "@tanstack/react-query";
import { ChevronRight, FileText, Layers, Shapes } from "lucide-react";
import type { ReactNode } from "react";
import { Link, useParams } from "react-router";

import { EvidenceLinks } from "../../components/EvidenceLink";
import { PageHeader } from "../../components/PageHeader";
import { QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { humanize, plural } from "../../lib/format";
import { paths } from "../../routes";
import { useApi } from "../../session";
import { REPORT_KIND } from "./hooks";

function memberLink(workspaceId: string, member: CommunityMember): string {
  return member.node_type === "paper"
    ? paths.paper(workspaceId, member.canonical_id)
    : paths.entity(workspaceId, member.canonical_id);
}

function byWeight(a: CommunityMember, b: CommunityMember): number {
  return b.weight - a.weight || a.label.localeCompare(b.label);
}

function Count({ children }: { children: ReactNode }) {
  return (
    <Badge tone="neutral" className="tabular-nums">
      {children}
    </Badge>
  );
}

function Findings({ workspaceId, detail }: { workspaceId: string; detail: CommunityDetail }) {
  const papers = new Map(
    detail.members
      .filter((member) => member.node_type === "paper")
      .map((member) => [member.canonical_id, member.label]),
  );
  return (
    <Panel
      title="Findings"
      description="Each finding links to the passages it rests on."
      actions={<Count>{detail.findings.length}</Count>}
    >
      {detail.findings.length === 0 ? (
        <p className="m-0 text-[0.8125rem] text-fg-muted">This group has no findings.</p>
      ) : (
        <ol className="m-0 grid list-none gap-3 p-0">
          {detail.findings.map((finding, index) => {
            const sources = finding.paper_ids
              .map((paper) => papers.get(paper))
              .filter(Boolean)
              .join("; ");
            return (
              <li
                key={index}
                className="flex min-w-0 gap-3 rounded-lg border border-border bg-surface px-4 py-3"
              >
                <span
                  aria-hidden="true"
                  className="mt-0.5 inline-flex size-6 shrink-0 items-center justify-center rounded-full bg-accent-soft text-xs font-semibold text-accent-soft-fg tabular-nums"
                >
                  {index + 1}
                </span>
                <div className="grid min-w-0 flex-1 gap-2">
                  <p className="m-0 text-[0.875rem] leading-relaxed text-fg">{finding.text}</p>
                  <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5">
                    {sources ? (
                      <span className="inline-flex min-w-0 items-start gap-1.5 text-xs text-fg-muted">
                        <FileText aria-hidden="true" className="mt-px size-3.5 shrink-0" />
                        <span className="min-w-0">{sources}</span>
                      </span>
                    ) : null}
                    <EvidenceLinks workspaceId={workspaceId} spanIds={finding.evidence_span_ids} />
                  </div>
                </div>
              </li>
            );
          })}
        </ol>
      )}
    </Panel>
  );
}

function Members({ workspaceId, detail }: { workspaceId: string; detail: CommunityDetail }) {
  const papers = detail.members.filter((m) => m.node_type === "paper").sort(byWeight);
  const entities = detail.members.filter((m) => m.node_type !== "paper").sort(byWeight);
  return (
    <Panel
      title="Members"
      description="Ordered by how strongly each is tied to the rest of the group."
    >
      <div className="grid gap-5">
        <div className="grid gap-2">
          <h3 className="m-0 text-[0.6875rem] font-semibold tracking-wide text-fg-subtle uppercase">
            {plural(papers.length, "paper")}
          </h3>
          <ul className="m-0 grid list-none gap-1 p-0">
            {papers.map((member) => (
              <li key={member.canonical_id} className="flex min-w-0 items-start gap-2">
                <FileText aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-fg-subtle" />
                <Link
                  to={memberLink(workspaceId, member)}
                  className="min-w-0 text-[0.8125rem] leading-snug"
                >
                  {member.label}
                </Link>
              </li>
            ))}
          </ul>
        </div>
        <div className="grid gap-2">
          <h3 className="m-0 text-[0.6875rem] font-semibold tracking-wide text-fg-subtle uppercase">
            {plural(entities.length, "entity", "entities")}
          </h3>
          <ul className="m-0 flex list-none flex-wrap gap-1.5 p-0">
            {entities.map((member) => (
              <li
                key={member.canonical_id}
                className="inline-flex max-w-full items-center gap-1.5 rounded-md border border-border bg-surface-2 px-2 py-1"
              >
                <Link
                  to={memberLink(workspaceId, member)}
                  className="min-w-0 truncate text-[0.8125rem]"
                >
                  {member.label}
                </Link>
                {member.entity_type ? (
                  <span className="shrink-0 text-xs text-fg-subtle">
                    · {humanize(member.entity_type)}
                  </span>
                ) : null}
              </li>
            ))}
          </ul>
        </div>
      </div>
    </Panel>
  );
}

export function ThemePage() {
  const { workspaceId = "", communityId = "" } = useParams();
  const api = useApi();
  const detail = useQuery({
    queryKey: ["w", workspaceId, "graphrag", "community", communityId],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/graphrag/communities/{community_id}", {
          params: { path: { workspace_id: workspaceId, community_id: communityId } },
        }),
      ),
  });

  return (
    <QueryState query={detail} what="group">
      {(group) => (
        <div className="grid gap-6">
          <PageHeader
            title={group.title}
            context={
              <span className="inline-flex flex-wrap items-center gap-1">
                <Link to={paths.themes(workspaceId)}>Themes</Link>
                {group.parent ? (
                  <>
                    <ChevronRight aria-hidden="true" className="size-3.5 text-fg-subtle" />
                    <span>part of</span>
                    <Link to={paths.theme(workspaceId, group.parent.id)}>{group.parent.title}</Link>
                  </>
                ) : null}
              </span>
            }
            description={`${plural(group.paper_count, "paper")} and ${plural(group.entity_count, "entity", "entities")} · index version ${group.index_version}`}
            meta={
              <StatusBadge tone={group.report_kind === "model" ? "pending" : "ok"}>
                {REPORT_KIND[group.report_kind]}
              </StatusBadge>
            }
          />
          <Notice tone="info" title="A guide, not evidence">
            This summary was generated from the knowledge graph. Answers never cite it: read the
            passages each finding links to.
          </Notice>
          <div className="grid items-start gap-6 xl:grid-cols-[minmax(0,1fr)_22rem]">
            <div className="grid min-w-0 gap-6">
              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2">
                    <Shapes aria-hidden="true" className="size-4 text-fg-subtle" />
                    Summary
                  </CardTitle>
                </CardHeader>
                <CardContent>
                  <p className="m-0 max-w-[80ch] text-[0.875rem] leading-relaxed text-fg">
                    {group.summary}
                  </p>
                </CardContent>
              </Card>
              <Findings workspaceId={workspaceId} detail={group} />
            </div>
            <div className="grid min-w-0 gap-6">
              <Members workspaceId={workspaceId} detail={group} />
              {group.children.length > 0 ? (
                <Panel title="Narrower groups" actions={<Count>{group.children.length}</Count>}>
                  <ul className="m-0 grid list-none gap-1 p-0">
                    {group.children.map((child) => (
                      <li key={child.id} className="flex min-w-0 items-start gap-2">
                        <Layers
                          aria-hidden="true"
                          className="mt-0.5 size-4 shrink-0 text-fg-subtle"
                        />
                        <Link
                          to={paths.theme(workspaceId, child.id)}
                          className="min-w-0 text-[0.8125rem]"
                        >
                          {child.title}
                        </Link>
                      </li>
                    ))}
                  </ul>
                </Panel>
              ) : null}
            </div>
          </div>
        </div>
      )}
    </QueryState>
  );
}
