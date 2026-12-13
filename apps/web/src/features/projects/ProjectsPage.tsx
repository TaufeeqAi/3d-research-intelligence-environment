import { EmptyState } from "@research/ui";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { PageHeader } from "../../components/PageHeader";
import { ActionError, QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { formatDate } from "../../lib/format";
import { useCan } from "../../lib/hooks";
import { paths } from "../../routes";
import { useApi } from "../../session";
import { useProjects } from "./hooks";

function CreateProject({ workspaceId }: { workspaceId: string }) {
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
      void navigate(paths.project(workspaceId, project.id, "papers"));
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    if (name.trim()) create.mutate();
  }

  return (
    <section aria-labelledby="new-project-heading" className="section">
      <h2 id="new-project-heading">New project</h2>
      <form className="form" onSubmit={submit}>
        <div className="field">
          <label htmlFor="project-name">Name</label>
          <input
            id="project-name"
            required
            maxLength={200}
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
        </div>
        <div className="field">
          <label htmlFor="project-focus">Research focus (optional)</label>
          <input
            id="project-focus"
            maxLength={500}
            value={focus}
            placeholder="For example: long-horizon consistency of video world models"
            onChange={(event) => setFocus(event.target.value)}
          />
        </div>
        <div className="actions">
          <button type="submit" className="button button--primary" disabled={create.isPending}>
            {create.isPending ? "Creating…" : "Create project"}
          </button>
        </div>
        <ActionError error={create.error} />
      </form>
    </section>
  );
}

export function ProjectsPage() {
  const { workspaceId = "" } = useParams();
  const can = useCan(workspaceId);
  const projects = useProjects(workspaceId);

  return (
    <div className="stack">
      <PageHeader
        title="Projects"
        description="A project is a set of papers selected from the library. Questions, searches and result comparisons only use the papers in the project."
      />
      <section aria-labelledby="projects-heading" className="section">
        <h2 id="projects-heading">Projects</h2>
        <QueryState query={projects} what="projects">
          {({ items }) =>
            items.length === 0 ? (
              <EmptyState title="No projects yet">
                {can("manage_projects")
                  ? "Create one below, then add papers from the library."
                  : "Someone with permission to manage projects can create one."}
              </EmptyState>
            ) : (
              <ul className="item-list">
                {items.map((project) => (
                  <li key={project.id} className="item">
                    <Link to={paths.project(workspaceId, project.id)} className="item__title">
                      {project.name}
                    </Link>
                    {project.research_focus ? (
                      <p className="no-margin">{project.research_focus}</p>
                    ) : null}
                    <p className="muted small no-margin">
                      Created {formatDate(project.created_at)}
                    </p>
                  </li>
                ))}
              </ul>
            )
          }
        </QueryState>
      </section>
      {can("manage_projects") ? <CreateProject workspaceId={workspaceId} /> : null}
    </div>
  );
}
