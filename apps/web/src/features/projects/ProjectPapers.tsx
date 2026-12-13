import type { Paper } from "@research/api-client";
import { EmptyState } from "@research/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";

import { RetractionTag } from "../../components/Badges";
import { ActionError, QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { identifierText, plural } from "../../lib/format";
import { useCan } from "../../lib/hooks";
import { paths } from "../../routes";
import { useApi } from "../../session";
import { useProject, useProjectPapers } from "./hooks";

const LIBRARY_PAGE = 200;

/** Invalidates everything computed from the project's papers. */
function useRefreshProject(workspaceId: string, projectId: string) {
  const queryClient = useQueryClient();
  return () =>
    queryClient.invalidateQueries({ queryKey: ["w", workspaceId, "project", projectId] });
}

function AddPapers({
  workspaceId,
  projectId,
  selected,
}: {
  workspaceId: string;
  projectId: string;
  selected: Set<string>;
}) {
  const api = useApi();
  const refresh = useRefreshProject(workspaceId, projectId);
  const [filter, setFilter] = useState("");
  const [offset, setOffset] = useState(0);
  const library = useQuery({
    queryKey: ["w", workspaceId, "papers", "picker", offset],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/papers", {
          params: { path: { workspace_id: workspaceId }, query: { limit: LIBRARY_PAGE, offset } },
        }),
      ),
  });
  const add = useMutation({
    mutationFn: (paperId: string) =>
      unwrap(
        api.PUT("/api/v1/workspaces/{workspace_id}/projects/{project_id}/papers/{paper_id}", {
          params: { path: { workspace_id: workspaceId, project_id: projectId, paper_id: paperId } },
        }),
      ),
    onSuccess: refresh,
  });
  const needle = filter.trim().toLowerCase();

  return (
    <section aria-labelledby="add-papers-heading" className="section">
      <h2 id="add-papers-heading">Add papers from the library</h2>
      <div className="field">
        <label htmlFor="paper-filter">Filter by title</label>
        <input
          id="paper-filter"
          type="search"
          value={filter}
          onChange={(event) => setFilter(event.target.value)}
        />
      </div>
      <ActionError error={add.error} />
      <QueryState query={library} what="library">
        {({ items }) => {
          const candidates = items.filter(
            (paper) =>
              !selected.has(paper.id) && (!needle || paper.title.toLowerCase().includes(needle)),
          );
          return (
            <>
              {candidates.length === 0 ? (
                <p className="muted">
                  {items.length === 0 && offset === 0 ? (
                    <>
                      The library is empty.{" "}
                      <Link to={paths.library(workspaceId)}>Upload papers</Link> first.
                    </>
                  ) : (
                    "No other papers match."
                  )}
                </p>
              ) : (
                <ul className="item-list">
                  {candidates.map((paper) => (
                    <li key={paper.id} className="item item--row">
                      <span>
                        <span className="item__title">{paper.title}</span>
                        <RetractionTag status={paper.retraction_status} />
                      </span>
                      <button
                        type="button"
                        className="button"
                        disabled={add.isPending && add.variables === paper.id}
                        onClick={() => add.mutate(paper.id)}
                        aria-label={`Add ${paper.title} to the project`}
                      >
                        Add
                      </button>
                    </li>
                  ))}
                </ul>
              )}
              {offset > 0 || items.length === LIBRARY_PAGE ? (
                <div className="pager">
                  <button
                    type="button"
                    disabled={offset === 0}
                    onClick={() => setOffset(Math.max(0, offset - LIBRARY_PAGE))}
                  >
                    Previous
                  </button>
                  <button
                    type="button"
                    disabled={items.length < LIBRARY_PAGE}
                    onClick={() => setOffset(offset + LIBRARY_PAGE)}
                  >
                    Next
                  </button>
                </div>
              ) : null}
            </>
          );
        }}
      </QueryState>
    </section>
  );
}

function PaperRow({
  workspaceId,
  projectId,
  paper,
  canRemove,
}: {
  workspaceId: string;
  projectId: string;
  paper: Paper;
  canRemove: boolean;
}) {
  const api = useApi();
  const refresh = useRefreshProject(workspaceId, projectId);
  const remove = useMutation({
    mutationFn: () =>
      unwrap(
        api.DELETE("/api/v1/workspaces/{workspace_id}/projects/{project_id}/papers/{paper_id}", {
          params: {
            path: { workspace_id: workspaceId, project_id: projectId, paper_id: paper.id },
          },
        }),
      ),
    onSuccess: refresh,
  });
  return (
    <li className="item item--row">
      <span>
        <Link to={paths.paper(workspaceId, paper.id)} className="item__title">
          {paper.title}
        </Link>
        <RetractionTag status={paper.retraction_status} />
        {identifierText(paper) ? (
          <span className="muted small"> · {identifierText(paper)}</span>
        ) : null}
        <ActionError error={remove.error} />
      </span>
      {canRemove ? (
        <button
          type="button"
          className="button button--quiet"
          disabled={remove.isPending}
          onClick={() => remove.mutate()}
          aria-label={`Remove ${paper.title} from the project`}
        >
          Remove
        </button>
      ) : null}
    </li>
  );
}

export function ProjectPapers() {
  const { workspaceId, project } = useProject();
  const can = useCan(workspaceId);
  const papers = useProjectPapers(workspaceId, project.id);
  const canManage = can("manage_projects");

  return (
    <div className="stack">
      <section aria-labelledby="project-papers-heading" className="section">
        <h2 id="project-papers-heading">Papers in this project</h2>
        <QueryState query={papers} what="project papers">
          {({ items }) =>
            items.length === 0 ? (
              <EmptyState title="No papers selected">
                {canManage
                  ? "Add papers from the library below. Only these papers are searched and used for answers."
                  : "Someone with permission to manage projects can add papers."}
              </EmptyState>
            ) : (
              <>
                <p className="muted small">
                  {plural(items.length, "paper")}. Removing a paper keeps it in the library with
                  everything extracted from it.
                </p>
                <ul className="item-list">
                  {items.map((paper) => (
                    <PaperRow
                      key={paper.id}
                      workspaceId={workspaceId}
                      projectId={project.id}
                      paper={paper}
                      canRemove={canManage}
                    />
                  ))}
                </ul>
              </>
            )
          }
        </QueryState>
      </section>
      {canManage && papers.data ? (
        <AddPapers
          workspaceId={workspaceId}
          projectId={project.id}
          selected={new Set(papers.data.items.map((paper) => paper.id))}
        />
      ) : null}
    </div>
  );
}
