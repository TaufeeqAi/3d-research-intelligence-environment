import { EmptyState } from "@research/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";

import { PageHeader } from "../../components/PageHeader";
import { ActionError, QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { formatDate } from "../../lib/format";
import { useMe } from "../../lib/hooks";
import { paths } from "../../routes";
import { useApi } from "../../session";

export function HomePage() {
  const api = useApi();
  const workspaces = useQuery({
    queryKey: ["workspaces"],
    queryFn: () => unwrap(api.GET("/api/v1/workspaces")),
  });
  const me = useMe();
  const names = new Map(me.data?.roles.map((r) => [r.organization_id, r.organization_name]));

  return (
    <div className="stack">
      <PageHeader
        title="Workspaces"
        description="A workspace holds a lab's paper library, its projects and everything extracted from the papers."
        actions={<Link to={paths.system()}>System status</Link>}
      />
      <QueryState query={workspaces} what="workspaces">
        {({ items }) =>
          items.length === 0 ? (
            <EmptyState title="No workspaces yet">
              Create one below, or ask an organization administrator for access.
            </EmptyState>
          ) : (
            <ul className="card-list">
              {items.map((workspace) => (
                <li key={workspace.id} className="card">
                  <Link to={paths.library(workspace.id)} className="card__title">
                    {workspace.name}
                  </Link>
                  <p className="muted">
                    {names.get(workspace.organization_id) ?? "Organization"} · created{" "}
                    {formatDate(workspace.created_at)}
                  </p>
                </li>
              ))}
            </ul>
          )
        }
      </QueryState>
      <CreateWorkspace />
    </div>
  );
}

function CreateWorkspace() {
  const api = useApi();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const me = useMe();
  const organizations = (me.data?.roles ?? []).filter((role) =>
    role.permissions.includes("manage_workspaces"),
  );
  const [name, setName] = useState("");
  const [organization, setOrganization] = useState("");
  const chosen = organization || organizations[0]?.organization_id || "";

  const create = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/workspaces", {
          body: { organization_id: chosen, name: name.trim() },
        }),
      ),
    onSuccess: async (workspace) => {
      await queryClient.invalidateQueries({ queryKey: ["workspaces"] });
      void navigate(paths.library(workspace.id));
    },
  });

  if (organizations.length === 0) return null;

  function submit(event: FormEvent) {
    event.preventDefault();
    if (name.trim() && chosen) create.mutate();
  }

  return (
    <section className="section" aria-labelledby="new-workspace">
      <h2 id="new-workspace">New workspace</h2>
      <form className="form form--inline" onSubmit={submit}>
        <label className="field">
          <span>Name</span>
          <input value={name} onChange={(event) => setName(event.target.value)} required />
        </label>
        {organizations.length > 1 ? (
          <label className="field">
            <span>Organization</span>
            <select value={chosen} onChange={(event) => setOrganization(event.target.value)}>
              {organizations.map((role) => (
                <option key={role.organization_id} value={role.organization_id}>
                  {role.organization_name}
                </option>
              ))}
            </select>
          </label>
        ) : null}
        <button type="submit" className="button--primary" disabled={create.isPending}>
          Create workspace
        </button>
      </form>
      <ActionError error={create.error} />
    </section>
  );
}
