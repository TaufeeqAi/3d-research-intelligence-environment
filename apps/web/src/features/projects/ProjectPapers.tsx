import type { Paper } from "@research/api-client";
import {
  Button,
  Card,
  CardDescription,
  CardHeader,
  CardTitle,
  DataTable,
  EmptyState,
  Input,
  Spinner,
  toast,
  type Column,
} from "@research/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileText, Library, Plus, Search, X } from "lucide-react";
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

function FilterInput({
  id,
  label,
  value,
  onChange,
  placeholder,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  placeholder: string;
}) {
  return (
    <div className="grid gap-1.5">
      <label htmlFor={id} className="text-[0.8125rem] font-medium text-fg">
        {label}
      </label>
      <div className="relative">
        <Search
          aria-hidden="true"
          className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-fg-subtle"
        />
        <Input
          id={id}
          type="search"
          className="pl-9"
          placeholder={placeholder}
          value={value}
          onChange={(event) => onChange(event.target.value)}
        />
      </div>
    </div>
  );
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
    mutationFn: (paper: Paper) =>
      unwrap(
        api.PUT("/api/v1/workspaces/{workspace_id}/projects/{project_id}/papers/{paper_id}", {
          params: {
            path: { workspace_id: workspaceId, project_id: projectId, paper_id: paper.id },
          },
        }),
      ),
    onSuccess: async (_, paper) => {
      await refresh();
      toast.success("Paper added to the project", { description: paper.title });
    },
  });
  const needle = filter.trim().toLowerCase();

  return (
    <section aria-labelledby="add-papers-heading" className="lg:sticky lg:top-20">
      <Card className="flex max-h-[calc(100vh-7rem)] flex-col">
        <CardHeader className="block">
          <CardTitle id="add-papers-heading">Add papers from the library</CardTitle>
          <CardDescription>
            Only papers in the project are searched and used for answers.
          </CardDescription>
          <div className="mt-3">
            <FilterInput
              id="paper-filter"
              label="Filter by title"
              value={filter}
              onChange={setFilter}
              placeholder="Type part of a title…"
            />
          </div>
        </CardHeader>
        <div className="min-h-0 flex-1 overflow-y-auto">
          <div className="px-5 pt-3 empty:hidden">
            <ActionError error={add.error} />
          </div>
          <div className={library.isSuccess ? undefined : "px-5 py-2"}>
            <QueryState query={library} what="library">
              {({ items }) => {
                const candidates = items.filter(
                  (paper) =>
                    !selected.has(paper.id) &&
                    (!needle || paper.title.toLowerCase().includes(needle)),
                );
                return (
                  <>
                    {candidates.length === 0 ? (
                      <p className="m-0 px-5 py-6 text-center text-[0.8125rem] text-fg-muted">
                        {items.length === 0 && offset === 0 ? (
                          <>
                            The library is empty.{" "}
                            <Link to={paths.library(workspaceId)}>Upload papers</Link> first.
                          </>
                        ) : needle ? (
                          "No other papers match."
                        ) : (
                          "Every paper of the library is already in the project."
                        )}
                      </p>
                    ) : (
                      <ul className="m-0 list-none divide-y divide-border p-0">
                        {candidates.map((paper) => {
                          const adding = add.isPending && add.variables?.id === paper.id;
                          return (
                            <li key={paper.id} className="flex items-center gap-3 px-5 py-2.5">
                              <div className="min-w-0 flex-1">
                                <p className="m-0 line-clamp-2 text-[0.8125rem] font-medium text-fg">
                                  {paper.title}
                                  <RetractionTag status={paper.retraction_status} />
                                </p>
                                <p className="m-0 truncate text-xs text-fg-subtle">
                                  {[paper.year, identifierText(paper)]
                                    .filter(Boolean)
                                    .join(" · ") || "No identifiers"}
                                </p>
                              </div>
                              <Button
                                size="sm"
                                variant="secondary"
                                disabled={adding}
                                onClick={() => add.mutate(paper)}
                                aria-label={`Add ${paper.title} to the project`}
                              >
                                {adding ? <Spinner /> : <Plus />}
                                Add
                              </Button>
                            </li>
                          );
                        })}
                      </ul>
                    )}
                    {offset > 0 || items.length === LIBRARY_PAGE ? (
                      <div className="flex items-center justify-between gap-2 border-t border-border px-5 py-3">
                        <Button
                          size="sm"
                          disabled={offset === 0}
                          onClick={() => setOffset(Math.max(0, offset - LIBRARY_PAGE))}
                        >
                          Previous
                        </Button>
                        <Button
                          size="sm"
                          disabled={items.length < LIBRARY_PAGE}
                          onClick={() => setOffset(offset + LIBRARY_PAGE)}
                        >
                          Next
                        </Button>
                      </div>
                    ) : null}
                  </>
                );
              }}
            </QueryState>
          </div>
        </div>
      </Card>
    </section>
  );
}

function RemovePaper({
  workspaceId,
  projectId,
  paper,
}: {
  workspaceId: string;
  projectId: string;
  paper: Paper;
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
    onSuccess: async () => {
      await refresh();
      toast.success("Paper removed from the project", {
        description: "It stays in the library with everything extracted from it.",
      });
    },
  });
  return (
    <div className="flex flex-col items-end gap-1">
      <Button
        variant="ghost"
        size="sm"
        disabled={remove.isPending}
        onClick={() => remove.mutate()}
        aria-label={`Remove ${paper.title} from the project`}
      >
        {remove.isPending ? <Spinner /> : <X />}
        Remove
      </Button>
      <ActionError error={remove.error} />
    </div>
  );
}

function SelectedPapers({
  workspaceId,
  projectId,
  items,
  canManage,
}: {
  workspaceId: string;
  projectId: string;
  items: Paper[];
  canManage: boolean;
}) {
  const [filter, setFilter] = useState("");
  const needle = filter.trim().toLowerCase();
  const shown = needle
    ? items.filter((paper) =>
        `${paper.title} ${identifierText(paper)}`.toLowerCase().includes(needle),
      )
    : items;

  const columns: Column<Paper>[] = [
    {
      id: "title",
      header: "Title",
      rowHeader: true,
      sortValue: (paper) => paper.title,
      className: "min-w-64",
      cell: (paper) => (
        <div className="min-w-0">
          <Link
            to={paths.paper(workspaceId, paper.id)}
            className="font-medium text-fg hover:text-accent hover:no-underline"
          >
            {paper.title}
          </Link>
          <RetractionTag status={paper.retraction_status} />
          {identifierText(paper) ? (
            <p className="m-0 text-xs text-fg-subtle">{identifierText(paper)}</p>
          ) : null}
        </div>
      ),
    },
    {
      id: "year",
      header: "Year",
      align: "right",
      sortValue: (paper) => paper.year,
      cell: (paper) => paper.year ?? <span className="text-fg-subtle">—</span>,
    },
  ];
  if (canManage) {
    columns.push({
      id: "remove",
      header: <span className="sr-only">Actions</span>,
      align: "right",
      cell: (paper) => (
        <RemovePaper workspaceId={workspaceId} projectId={projectId} paper={paper} />
      ),
    });
  }

  return (
    <>
      {items.length > 8 ? (
        <div className="border-b border-border px-5 py-3">
          <FilterInput
            id="project-paper-filter"
            label="Filter the project's papers"
            value={filter}
            onChange={setFilter}
            placeholder="Title or identifier…"
          />
        </div>
      ) : null}
      <DataTable
        caption="Papers in this project"
        columns={columns}
        rows={shown}
        rowKey={(paper) => paper.id}
        empty={
          <p className="m-0 py-4 text-center text-[0.8125rem] text-fg-muted">
            No paper matches “{filter.trim()}”.
          </p>
        }
      />
    </>
  );
}

export function ProjectPapers() {
  const { workspaceId, project } = useProject();
  const can = useCan(workspaceId);
  const papers = useProjectPapers(workspaceId, project.id);
  const canManage = can("manage_projects");

  return (
    <div
      className={
        canManage && papers.data
          ? "grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(20rem,26rem)]"
          : "grid gap-6"
      }
    >
      <section aria-labelledby="project-papers-heading" className="min-w-0">
        <Card>
          <CardHeader>
            <div>
              <CardTitle id="project-papers-heading">Papers in this project</CardTitle>
              <CardDescription>
                {papers.data && papers.data.items.length > 0
                  ? `${plural(papers.data.items.length, "paper")}. Removing a paper keeps it in the library with everything extracted from it.`
                  : "Only these papers are searched and used for answers."}
              </CardDescription>
            </div>
            <Button asChild variant="secondary" size="sm">
              <Link to={paths.library(workspaceId)}>
                <Library />
                Library
              </Link>
            </Button>
          </CardHeader>
          <div className={papers.isSuccess ? undefined : "px-5 py-2"}>
            <QueryState query={papers} what="project papers">
              {({ items }) =>
                items.length === 0 ? (
                  <div className="p-5">
                    <EmptyState title="No papers selected" icon={FileText}>
                      {canManage
                        ? "Add papers from the library. Only these papers are searched and used for answers."
                        : "Someone with permission to manage projects can add papers."}
                    </EmptyState>
                  </div>
                ) : (
                  <SelectedPapers
                    workspaceId={workspaceId}
                    projectId={project.id}
                    items={items}
                    canManage={canManage}
                  />
                )
              }
            </QueryState>
          </div>
        </Card>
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
