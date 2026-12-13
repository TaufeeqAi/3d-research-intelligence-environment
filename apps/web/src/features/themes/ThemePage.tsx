import type { CommunityDetail, CommunityMember } from "@research/api-client";
import { Notice, StatusBadge } from "@research/ui";
import { useQuery } from "@tanstack/react-query";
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

function Findings({ workspaceId, detail }: { workspaceId: string; detail: CommunityDetail }) {
  const papers = new Map(
    detail.members
      .filter((member) => member.node_type === "paper")
      .map((member) => [member.canonical_id, member.label]),
  );
  return (
    <section aria-labelledby="findings-heading" className="section">
      <h2 id="findings-heading">Findings</h2>
      {detail.findings.length === 0 ? (
        <p className="muted">This group has no findings.</p>
      ) : (
        <ol className="item-list">
          {detail.findings.map((finding, index) => (
            <li key={index} className="item">
              <p className="no-margin">{finding.text}</p>
              <p className="item__meta">
                <span className="muted small">
                  {finding.paper_ids
                    .map((paper) => papers.get(paper))
                    .filter(Boolean)
                    .join("; ")}
                </span>
                <EvidenceLinks workspaceId={workspaceId} spanIds={finding.evidence_span_ids} />
              </p>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

function Members({ workspaceId, detail }: { workspaceId: string; detail: CommunityDetail }) {
  const papers = detail.members.filter((m) => m.node_type === "paper").sort(byWeight);
  const entities = detail.members.filter((m) => m.node_type !== "paper").sort(byWeight);
  return (
    <section aria-labelledby="members-heading" className="section">
      <h2 id="members-heading">Members</h2>
      <p className="muted small">Ordered by how strongly each is tied to the rest of the group.</p>
      <div className="grid-2">
        <div>
          <h3 className="small-heading">{plural(papers.length, "paper")}</h3>
          <ul className="plain-list">
            {papers.map((member) => (
              <li key={member.canonical_id}>
                <Link to={memberLink(workspaceId, member)}>{member.label}</Link>
              </li>
            ))}
          </ul>
        </div>
        <div>
          <h3 className="small-heading">{plural(entities.length, "entity", "entities")}</h3>
          <ul className="plain-list">
            {entities.map((member) => (
              <li key={member.canonical_id}>
                <Link to={memberLink(workspaceId, member)}>{member.label}</Link>
                {member.entity_type ? (
                  <span className="muted small"> · {humanize(member.entity_type)}</span>
                ) : null}
              </li>
            ))}
          </ul>
        </div>
      </div>
    </section>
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
        <div className="stack">
          <PageHeader
            title={group.title}
            context={
              <>
                <Link to={paths.themes(workspaceId)}>Themes</Link>
                {group.parent ? (
                  <>
                    {" · part of "}
                    <Link to={paths.theme(workspaceId, group.parent.id)}>{group.parent.title}</Link>
                  </>
                ) : null}
              </>
            }
            description={`${plural(group.paper_count, "paper")} and ${plural(group.entity_count, "entity", "entities")} · index version ${group.index_version}`}
            actions={
              <StatusBadge tone={group.report_kind === "model" ? "pending" : "ok"}>
                {REPORT_KIND[group.report_kind]}
              </StatusBadge>
            }
          />
          <Notice tone="info" title="A guide, not evidence">
            This summary was generated from the knowledge graph. Answers never cite it: read the
            passages each finding links to.
          </Notice>
          <p>{group.summary}</p>
          <Findings workspaceId={workspaceId} detail={group} />
          <Members workspaceId={workspaceId} detail={group} />
          {group.children.length > 0 ? (
            <section aria-labelledby="children-heading" className="section">
              <h2 id="children-heading">Narrower groups</h2>
              <ul className="plain-list">
                {group.children.map((child) => (
                  <li key={child.id}>
                    <Link to={paths.theme(workspaceId, child.id)}>{child.title}</Link>
                  </li>
                ))}
              </ul>
            </section>
          ) : null}
        </div>
      )}
    </QueryState>
  );
}
