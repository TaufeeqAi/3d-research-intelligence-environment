import {
  cn,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  initials,
} from "@research/ui";
import { Check, ChevronsUpDown, FolderOpen, Gauge, LayoutGrid, Plus } from "lucide-react";
import type { ReactNode } from "react";
import { Link, useLocation } from "react-router";

import { useProjects } from "../../features/projects/hooks";
import { plural } from "../../lib/format";
import { useMe, useWorkspaces } from "../../lib/hooks";
import { paths } from "../../routes";
import { BrandMark } from "./BrandMark";
import { useShellLocation } from "./location";
import { sectionFor, SETTINGS_GROUP, WORKSPACE_GROUPS, type SectionGroup } from "./navigation";

const itemClass = cn(
  "group flex h-8 items-center gap-2.5 rounded-md px-2.5 text-[0.8125rem] font-medium text-fg-muted no-underline",
  "transition-colors hover:bg-surface-3/70 hover:text-fg hover:no-underline",
  "aria-[current=page]:bg-surface aria-[current=page]:text-fg aria-[current=page]:shadow-xs",
  "aria-[current=page]:ring-1 aria-[current=page]:ring-border",
  "[&_svg]:size-4 [&_svg]:shrink-0 [&_svg]:text-fg-subtle aria-[current=page]:[&_svg]:text-accent",
);

function NavItem({
  to,
  current,
  icon,
  children,
  onNavigate,
}: {
  to: string;
  current: boolean;
  icon: ReactNode;
  children: ReactNode;
  onNavigate?: () => void;
}) {
  return (
    <Link
      to={to}
      className={itemClass}
      aria-current={current ? "page" : undefined}
      onClick={onNavigate}
    >
      {icon}
      <span className="truncate">{children}</span>
    </Link>
  );
}

function GroupLabel({ children }: { children: ReactNode }) {
  return (
    <p className="m-0 mt-5 mb-1.5 px-2.5 text-[0.6875rem] font-semibold tracking-wide text-fg-subtle uppercase first:mt-1">
      {children}
    </p>
  );
}

function WorkspaceSwitcher({ workspaceId }: { workspaceId?: string }) {
  const workspaces = useWorkspaces();
  const me = useMe();
  const current = workspaceId
    ? workspaces.data?.items.find((item) => item.id === workspaceId)
    : undefined;
  const name = current?.name ?? (workspaceId ? "Workspace" : "Choose a workspace");
  const organization = current
    ? me.data?.roles.find((role) => role.organization_id === current.organization_id)
        ?.organization_name
    : undefined;
  const subtitle = workspaces.data
    ? (organization ?? plural(workspaces.data.items.length, "workspace"))
    : "Loading…";

  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        className={cn(
          "flex w-full items-center gap-2.5 rounded-lg border border-border bg-surface px-2.5 py-2 text-left shadow-xs",
          "outline-none hover:border-border-strong focus-visible:ring-2 focus-visible:ring-ring",
        )}
        aria-label={`Workspace: ${name}. Switch workspace`}
      >
        <span
          aria-hidden="true"
          className="inline-flex size-7 shrink-0 items-center justify-center rounded-md bg-accent text-[0.6875rem] font-semibold text-accent-fg"
        >
          {current ? initials(current.name) : <LayoutGrid className="size-3.5" />}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[0.8125rem] font-semibold text-fg">{name}</span>
          <span className="block truncate text-[0.6875rem] text-fg-subtle">{subtitle}</span>
        </span>
        <ChevronsUpDown aria-hidden="true" className="size-4 shrink-0 text-fg-subtle" />
      </DropdownMenuTrigger>
      <DropdownMenuContent className="w-60">
        <DropdownMenuLabel>Workspaces</DropdownMenuLabel>
        {(workspaces.data?.items ?? []).map((workspace) => (
          <DropdownMenuItem key={workspace.id} asChild>
            <Link to={paths.overview(workspace.id)} className="no-underline hover:no-underline">
              <span
                aria-hidden="true"
                className="inline-flex size-5 items-center justify-center rounded bg-surface-3 text-[0.625rem] font-semibold text-fg-muted"
              >
                {initials(workspace.name)}
              </span>
              <span className="flex-1 truncate">{workspace.name}</span>
              {workspace.id === workspaceId ? <Check aria-label="Current" /> : null}
            </Link>
          </DropdownMenuItem>
        ))}
        <DropdownMenuSeparator />
        <DropdownMenuItem asChild>
          <Link to={paths.home()} className="no-underline hover:no-underline">
            <LayoutGrid />
            All workspaces
          </Link>
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function ProjectLinks({
  workspaceId,
  projectId,
  onNavigate,
}: {
  workspaceId: string;
  projectId?: string;
  onNavigate?: () => void;
}) {
  const projects = useProjects(workspaceId);
  const items = projects.data?.items ?? [];
  const shown = items.slice(0, 8);
  return (
    <>
      <div className="mt-5 mb-1.5 flex items-center justify-between px-2.5">
        <p className="m-0 text-[0.6875rem] font-semibold tracking-wide text-fg-subtle uppercase">
          Projects
        </p>
        <Link
          to={paths.projects(workspaceId)}
          onClick={onNavigate}
          className="inline-flex size-5 items-center justify-center rounded text-fg-subtle hover:bg-surface-3 hover:text-fg"
          aria-label="New project"
          title="New project"
        >
          <Plus className="size-3.5" />
        </Link>
      </div>
      {projects.isPending ? (
        <p className="m-0 px-2.5 py-1 text-xs text-fg-subtle">Loading…</p>
      ) : shown.length === 0 ? (
        <p className="m-0 px-2.5 py-1 text-xs text-fg-subtle">No projects yet</p>
      ) : (
        <ul className="m-0 grid list-none gap-0.5 p-0">
          {shown.map((project) => (
            <li key={project.id}>
              <NavItem
                to={paths.project(workspaceId, project.id)}
                current={project.id === projectId}
                icon={<FolderOpen />}
                onNavigate={onNavigate}
              >
                {project.name}
              </NavItem>
            </li>
          ))}
          {items.length > shown.length ? (
            <li>
              <Link
                to={paths.projects(workspaceId)}
                onClick={onNavigate}
                className="block px-2.5 py-1 text-xs text-fg-subtle"
              >
                All {items.length} projects
              </Link>
            </li>
          ) : null}
        </ul>
      )}
    </>
  );
}

function SectionLinks({
  group,
  workspaceId,
  current,
  inProject,
  onNavigate,
}: {
  group: SectionGroup;
  workspaceId: string;
  current: string | undefined;
  inProject: boolean;
  onNavigate?: () => void;
}) {
  return (
    <div>
      <GroupLabel>{group.label}</GroupLabel>
      <ul className="m-0 grid list-none gap-0.5 p-0">
        {group.sections.map((item) => (
          <li key={item.segment}>
            <NavItem
              to={item.to(workspaceId)}
              current={current === item.segment && !(item.segment === "projects" && inProject)}
              icon={<item.icon />}
              onNavigate={onNavigate}
            >
              {item.label}
            </NavItem>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** The app's navigation: the workspace, its sections and its projects. */
export function Sidebar({ onNavigate }: { onNavigate?: () => void }) {
  const { workspaceId, segment, projectId } = useShellLocation();
  const section = sectionFor(segment);
  const { pathname } = useLocation();

  return (
    <div className="flex h-full flex-col bg-sidebar">
      <div className="flex h-14 shrink-0 items-center gap-2.5 border-b border-border px-4">
        <Link
          to={workspaceId ? paths.overview(workspaceId) : paths.home()}
          onClick={onNavigate}
          className="flex items-center gap-2.5 text-fg no-underline hover:no-underline"
        >
          <BrandMark />
          <span className="text-[0.9375rem] font-semibold tracking-tight">
            Research Intelligence
          </span>
        </Link>
      </div>

      <div className="px-3 pt-3">
        <WorkspaceSwitcher workspaceId={workspaceId} />
      </div>

      <nav aria-label="Main" className="min-h-0 flex-1 overflow-y-auto px-3 pt-2 pb-4">
        {workspaceId ? (
          <>
            {WORKSPACE_GROUPS.map((group) => (
              <SectionLinks
                key={group.label}
                group={group}
                workspaceId={workspaceId}
                current={section?.segment}
                inProject={Boolean(projectId)}
                onNavigate={onNavigate}
              />
            ))}
            <ProjectLinks workspaceId={workspaceId} projectId={projectId} onNavigate={onNavigate} />
            <SectionLinks
              group={SETTINGS_GROUP}
              workspaceId={workspaceId}
              current={section?.segment}
              inProject={Boolean(projectId)}
              onNavigate={onNavigate}
            />
          </>
        ) : (
          <>
            <GroupLabel>Start</GroupLabel>
            <ul className="m-0 grid list-none gap-0.5 p-0">
              <li>
                <NavItem
                  to={paths.home()}
                  current={pathname === paths.home()}
                  icon={<LayoutGrid />}
                  onNavigate={onNavigate}
                >
                  Workspaces
                </NavItem>
              </li>
            </ul>
          </>
        )}
      </nav>

      <div className="shrink-0 border-t border-border p-3">
        <NavItem
          to={paths.system()}
          current={pathname === paths.system()}
          icon={<Gauge />}
          onNavigate={onNavigate}
        >
          System status
        </NavItem>
      </div>
    </div>
  );
}
