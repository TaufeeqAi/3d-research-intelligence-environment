import type { Project } from "@research/api-client";
import {
  Button,
  Dialog,
  DialogClose,
  DialogContent,
  DialogTrigger,
  EmptyState,
  Field,
  Input,
  toast,
} from "@research/ui";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, FolderOpen, FolderPlus, Search } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { PageHeader } from "../../components/PageHeader";
import { ActionError, QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { formatDate, formatRelative } from "../../lib/format";
import { useCan } from "../../lib/hooks";
import { paths } from "../../routes";
import { useApi } from "../../session";
import { useProjects } from "./hooks";

/** Projects are filtered on the page only once there are more than this many. */
const FILTER_FROM = 6;

function CreateProjectForm({ workspaceId }: { workspaceId: string }) {
  const api = useApi();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [focus, setFocus] = useState("");
  const create = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/workspaces/{workspace_id}/projects", {
          params: { path: { workspace_id: workspaceId } },
          body: { name: name.trim(), research_focus: focus.trim() || null },
        }),
      ),
    onSuccess: async (project) => {
      await queryClient.invalidateQueries({ queryKey: ["w", workspaceId, "projects"] });
      toast.success(`Project “${project.name}” created`, {
        description: "Add papers from the library to start asking questions.",
      });
      void navigate(paths.project(workspaceId, project.id, "papers"));
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    if (name.trim()) create.mutate();
  }

  return (
    <form className="grid gap-4" onSubmit={submit} aria-label="New project">
      <Field label="Name" id="project-name">
        <Input
          required
          maxLength={200}
          autoFocus
          value={name}
          placeholder="For example: World models"
          onChange={(event) => setName(event.target.value)}
        />
      </Field>
      <Field
        label="Research focus (optional)"
        id="project-focus"
        hint="One line on what the project investigates; it is shown with the project."
      >
        <Input
          maxLength={500}
          value={focus}
          placeholder="For example: long-horizon consistency of video world models"
          onChange={(event) => setFocus(event.target.value)}
        />
      </Field>
      <ActionError error={create.error} />
      <div className="flex justify-end gap-2">
        <DialogClose asChild>
          <Button variant="secondary">Cancel</Button>
        </DialogClose>
        <Button type="submit" variant="primary" disabled={create.isPending || !name.trim()}>
          {create.isPending ? "Creating…" : "Create project"}
        </Button>
      </div>
    </form>
  );
}

function CreateProject({ workspaceId }: { workspaceId: string }) {
  return (
    <Dialog>
      <DialogTrigger asChild>
        <Button variant="primary">
          <FolderPlus />
          New project
        </Button>
      </DialogTrigger>
      <DialogContent
        title="New project"
        description="A project is a set of papers chosen from the library. Questions, searches and comparisons use only those papers."
      >
        <CreateProjectForm workspaceId={workspaceId} />
      </DialogContent>
    </Dialog>
  );
}

function ProjectCard({ workspaceId, project }: { workspaceId: string; project: Project }) {
  return (
    <li className="group relative flex min-w-0 flex-col rounded-xl border border-border bg-surface p-5 shadow-card transition-[border-color,box-shadow] hover:border-border-strong hover:shadow-pop">
      <div className="flex items-start gap-3">
        <span
          aria-hidden="true"
          className="inline-flex size-9 shrink-0 items-center justify-center rounded-lg bg-accent-soft text-accent-soft-fg"
        >
          <FolderOpen className="size-4.5" />
        </span>
        <div className="min-w-0 flex-1">
          <h2 className="m-0 text-[0.9375rem] leading-6">
            <Link
              to={paths.project(workspaceId, project.id)}
              className="text-fg after:absolute after:inset-0 after:rounded-xl hover:no-underline group-hover:text-accent"
            >
              {project.name}
            </Link>
          </h2>
          <p className="m-0 mt-1 line-clamp-2 text-[0.8125rem] text-fg-muted">
            {project.research_focus ?? project.description ?? "No research focus set."}
          </p>
        </div>
      </div>
      <div className="mt-auto flex items-center justify-between gap-3 pt-4 text-xs text-fg-subtle">
        <span title={formatDate(project.created_at)}>
          Created {formatRelative(project.created_at)}
        </span>
        <ArrowRight
          aria-hidden="true"
          className="size-4 transition-transform group-hover:translate-x-0.5 group-hover:text-accent"
        />
      </div>
    </li>
  );
}

function ProjectGrid({
  workspaceId,
  items,
  canManage,
}: {
  workspaceId: string;
  items: Project[];
  canManage: boolean;
}) {
  const [filter, setFilter] = useState("");
  const needle = filter.trim().toLowerCase();
  const shown = needle
    ? items.filter((project) =>
        `${project.name} ${project.research_focus ?? ""} ${project.description ?? ""}`
          .toLowerCase()
          .includes(needle),
      )
    : items;

  if (items.length === 0) {
    return (
      <EmptyState
        title="No projects yet"
        icon={FolderOpen}
        action={canManage ? <CreateProject workspaceId={workspaceId} /> : undefined}
      >
        {canManage
          ? "Create one, then add papers from the library."
          : "Someone with permission to manage projects can create one."}
      </EmptyState>
    );
  }

  return (
    <div className="grid gap-4">
      {items.length > FILTER_FROM ? (
        <div className="relative max-w-sm">
          <Search
            aria-hidden="true"
            className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-fg-subtle"
          />
          <Input
            type="search"
            aria-label="Filter projects"
            placeholder="Filter projects…"
            className="pl-9"
            value={filter}
            onChange={(event) => setFilter(event.target.value)}
          />
        </div>
      ) : null}
      {shown.length === 0 ? (
        <p className="m-0 text-[0.8125rem] text-fg-muted">No project matches “{filter.trim()}”.</p>
      ) : (
        <ul
          aria-label="Projects"
          className="m-0 grid list-none grid-cols-1 gap-4 p-0 md:grid-cols-2 xl:grid-cols-3"
        >
          {shown.map((project) => (
            <ProjectCard key={project.id} workspaceId={workspaceId} project={project} />
          ))}
        </ul>
      )}
    </div>
  );
}

export function ProjectsPage() {
  const { workspaceId = "" } = useParams();
  const can = useCan(workspaceId);
  const projects = useProjects(workspaceId);
  const canManage = can("manage_projects");

  return (
    <div className="grid gap-6">
      <PageHeader
        title="Projects"
        description="A project is a set of papers selected from the library. Questions, searches and result comparisons only use the papers in the project."
        actions={canManage ? <CreateProject workspaceId={workspaceId} /> : undefined}
      />
      <QueryState query={projects} what="projects">
        {({ items }) => (
          <ProjectGrid workspaceId={workspaceId} items={items} canManage={canManage} />
        )}
      </QueryState>
    </div>
  );
}
