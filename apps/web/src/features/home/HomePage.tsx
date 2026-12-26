import {
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  EmptyState,
  Field,
  initials,
  Input,
  Select,
  Skeleton,
  toast,
} from "@research/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Building2, LayoutGrid, Plus } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";

import { PageHeader } from "../../components/PageHeader";
import { ActionError, QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { formatDate, formatRelative } from "../../lib/format";
import { useMe } from "../../lib/hooks";
import { paths } from "../../routes";
import { useApi } from "../../session";
import { DeletedWorkspaces } from "../data/DeletedWorkspaces";

export function HomePage() {
  const api = useApi();
  const workspaces = useQuery({
    queryKey: ["workspaces"],
    queryFn: () => unwrap(api.GET("/api/v1/workspaces")),
  });
  const me = useMe();
  const names = new Map(me.data?.roles.map((r) => [r.organization_id, r.organization_name]));

  return (
    <div className="grid gap-6">
      <PageHeader
        title="Workspaces"
        description="A workspace holds a lab's paper library, its projects and everything extracted from the papers."
      />
      {workspaces.isPending ? (
        <div aria-busy="true" className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          <p className="sr-only">Loading workspaces…</p>
          {Array.from({ length: 3 }, (_, index) => (
            <Skeleton key={index} className="h-28 rounded-xl" />
          ))}
        </div>
      ) : (
        <QueryState query={workspaces} what="workspaces">
          {({ items }) =>
            items.length === 0 ? (
              <EmptyState title="No workspaces yet" icon={LayoutGrid}>
                <p>Create one below, or ask an organization administrator for access.</p>
              </EmptyState>
            ) : (
              <ul className="m-0 grid list-none gap-4 p-0 sm:grid-cols-2 xl:grid-cols-3">
                {items.map((workspace) => (
                  <li key={workspace.id}>
                    <Link
                      to={paths.overview(workspace.id)}
                      className="group flex h-full items-start gap-4 rounded-xl border border-border bg-surface p-5 text-fg shadow-card transition-[border-color,box-shadow] hover:border-border-strong hover:no-underline hover:shadow-pop"
                    >
                      <span
                        aria-hidden="true"
                        className="inline-flex size-11 shrink-0 items-center justify-center rounded-lg bg-accent text-sm font-semibold text-accent-fg"
                      >
                        {initials(workspace.name)}
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-[0.9375rem] font-semibold">
                          {workspace.name}
                        </span>
                        <span className="mt-0.5 flex items-center gap-1.5 truncate text-[0.8125rem] text-fg-muted">
                          <Building2 aria-hidden="true" className="size-3.5 shrink-0" />
                          {names.get(workspace.organization_id) ?? "Organization"}
                        </span>
                        <span
                          className="mt-2 block text-xs text-fg-subtle"
                          title={formatDate(workspace.created_at)}
                        >
                          Created {formatRelative(workspace.created_at)}
                        </span>
                      </span>
                      <ArrowRight
                        aria-hidden="true"
                        className="mt-1 size-4 shrink-0 text-fg-subtle transition-transform group-hover:translate-x-0.5 group-hover:text-accent"
                      />
                    </Link>
                  </li>
                ))}
              </ul>
            )
          }
        </QueryState>
      )}
      <CreateWorkspace />
      <DeletedWorkspaces />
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
      toast.success(`Workspace “${workspace.name}” created`);
      void navigate(paths.library(workspace.id));
    },
  });

  if (organizations.length === 0) return null;

  function submit(event: FormEvent) {
    event.preventDefault();
    if (name.trim() && chosen) create.mutate();
  }

  return (
    <section aria-labelledby="new-workspace">
      <Card>
        <CardHeader>
          <div>
            <CardTitle id="new-workspace">New workspace</CardTitle>
            <CardDescription>
              Give the lab's library a name; papers, projects and reviews live inside it.
            </CardDescription>
          </div>
        </CardHeader>
        <CardContent className="grid gap-3">
          <form className="flex flex-wrap items-end gap-3" onSubmit={submit}>
            <Field label="Name" className="w-full max-w-sm">
              <Input
                value={name}
                placeholder="e.g. World models"
                onChange={(event) => setName(event.target.value)}
                required
              />
            </Field>
            {organizations.length > 1 ? (
              <Field label="Organization" className="w-full max-w-xs">
                <Select value={chosen} onChange={(event) => setOrganization(event.target.value)}>
                  {organizations.map((role) => (
                    <option key={role.organization_id} value={role.organization_id}>
                      {role.organization_name}
                    </option>
                  ))}
                </Select>
              </Field>
            ) : null}
            <Button type="submit" variant="primary" disabled={create.isPending}>
              <Plus />
              Create workspace
            </Button>
          </form>
          <ActionError error={create.error} />
        </CardContent>
      </Card>
    </section>
  );
}
