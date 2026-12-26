import {
  Avatar,
  Button,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  Kbd,
} from "@research/ui";
import {
  Check,
  ChevronRight,
  Gauge,
  LogOut,
  Menu,
  Monitor,
  MonitorX,
  Moon,
  Search,
  Sun,
} from "lucide-react";
import { Fragment, useState } from "react";
import { Link } from "react-router";

import { SignOutEverywhereDialog } from "../../features/access/SignOutEverywhere";
import { useProjects } from "../../features/projects/hooks";
import { useMe, useWorkspace } from "../../lib/hooks";
import { useTheme, type ThemePreference } from "../../lib/theme";
import { paths } from "../../routes";
import { useSession } from "../../session";
import { useShellLocation } from "./location";
import { sectionFor } from "./navigation";

const PROJECT_SECTION_LABEL: Record<string, string> = {
  papers: "Papers",
  ask: "Ask",
  search: "Search",
  results: "Compare results",
  runs: "Saved answers",
  conflicts: "Conflicts",
  gaps: "Gaps",
  hypotheses: "Hypotheses",
  data: "Export and deletion",
};

interface Crumb {
  label: string;
  to?: string;
}

function WorkspaceCrumbs({ workspaceId }: { workspaceId: string }) {
  const { segment, projectId, projectSection } = useShellLocation();
  const workspace = useWorkspace(workspaceId);
  const projects = useProjects(workspaceId);
  const section = sectionFor(segment);
  const project = projectId
    ? projects.data?.items.find((item) => item.id === projectId)
    : undefined;

  const crumbs: Crumb[] = [
    { label: workspace.data?.name ?? "Workspace", to: paths.overview(workspaceId) },
  ];
  if (section) crumbs.push({ label: section.label, to: section.to(workspaceId) });
  if (projectId) {
    crumbs.push({
      label: project?.name ?? "Project",
      to: paths.project(workspaceId, projectId),
    });
    const label = projectSection ? PROJECT_SECTION_LABEL[projectSection] : undefined;
    if (label) crumbs.push({ label });
  }
  return <CrumbTrail crumbs={crumbs} />;
}

function CrumbTrail({ crumbs }: { crumbs: Crumb[] }) {
  return (
    <ol className="m-0 flex min-w-0 list-none items-center gap-1 p-0 text-[0.8125rem]">
      {crumbs.map((crumb, index) => {
        const last = index === crumbs.length - 1;
        return (
          <Fragment key={`${crumb.label}-${index}`}>
            {index > 0 ? (
              <li aria-hidden="true" className="text-fg-subtle">
                <ChevronRight className="size-3.5" />
              </li>
            ) : null}
            <li className={last ? "min-w-0 truncate" : "hidden min-w-0 truncate sm:block"}>
              {crumb.to && !last ? (
                <Link to={crumb.to} className="text-fg-muted hover:text-fg hover:no-underline">
                  {crumb.label}
                </Link>
              ) : (
                <span className="font-medium text-fg" aria-current={last ? "page" : undefined}>
                  {crumb.label}
                </span>
              )}
            </li>
          </Fragment>
        );
      })}
    </ol>
  );
}

function Breadcrumbs() {
  const { workspaceId } = useShellLocation();
  return (
    <nav aria-label="Breadcrumb" className="min-w-0">
      {workspaceId ? (
        <WorkspaceCrumbs workspaceId={workspaceId} />
      ) : (
        <CrumbTrail crumbs={[{ label: "Workspaces" }]} />
      )}
    </nav>
  );
}

const THEMES: { value: ThemePreference; label: string; icon: typeof Sun }[] = [
  { value: "light", label: "Light", icon: Sun },
  { value: "dark", label: "Dark", icon: Moon },
  { value: "system", label: "System", icon: Monitor },
];

export function ThemeMenu() {
  const { preference, resolved, setPreference } = useTheme();
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="icon-sm" aria-label="Colour theme">
          {resolved === "dark" ? <Moon /> : <Sun />}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="min-w-40">
        <DropdownMenuLabel>Theme</DropdownMenuLabel>
        {THEMES.map(({ value, label, icon: Icon }) => (
          <DropdownMenuItem key={value} onSelect={() => setPreference(value)}>
            <Icon />
            <span className="flex-1">{label}</span>
            {preference === value ? <Check aria-label="Selected" /> : null}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function UserMenu() {
  const { account, signOut } = useSession();
  const me = useMe();
  const [everywhere, setEverywhere] = useState(false);
  const name = me.data?.display_name ?? account ?? "";
  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button
            type="button"
            aria-label={`Account: ${name}`}
            className="inline-flex items-center gap-2 rounded-full p-0.5 outline-none hover:bg-surface-2 focus-visible:ring-2 focus-visible:ring-ring"
          >
            <Avatar name={name} />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-60">
          <div className="flex items-center gap-2.5 px-2 py-2">
            <Avatar name={name} className="size-8" />
            <div className="min-w-0">
              <p className="m-0 truncate text-sm font-medium text-fg">{name}</p>
              {account ? <p className="m-0 truncate text-xs text-fg-subtle">{account}</p> : null}
            </div>
          </div>
          {me.data?.roles.length ? (
            <>
              <DropdownMenuSeparator />
              <DropdownMenuLabel>Organizations</DropdownMenuLabel>
              {me.data.roles.map((role) => (
                <p
                  key={role.organization_id}
                  className="m-0 flex items-center justify-between gap-2 px-2 py-1 text-[0.8125rem] text-fg"
                >
                  <span className="truncate">{role.organization_name}</span>
                  <span className="shrink-0 text-xs text-fg-subtle capitalize">
                    {role.role.replaceAll("_", " ")}
                  </span>
                </p>
              ))}
            </>
          ) : null}
          <DropdownMenuSeparator />
          <DropdownMenuItem asChild>
            <Link to={paths.system()} className="no-underline hover:no-underline">
              <Gauge />
              System status
            </Link>
          </DropdownMenuItem>
          <DropdownMenuItem destructive onSelect={() => signOut()}>
            <LogOut />
            Sign out
          </DropdownMenuItem>
          <DropdownMenuItem destructive onSelect={() => setEverywhere(true)}>
            <MonitorX />
            Sign out everywhere…
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <SignOutEverywhereDialog open={everywhere} onOpenChange={setEverywhere} />
    </>
  );
}

export function Topbar({
  onOpenNavigation,
  onOpenSearch,
}: {
  onOpenNavigation: () => void;
  onOpenSearch: () => void;
}) {
  return (
    <header className="sticky top-0 z-30 flex h-14 shrink-0 items-center gap-3 border-b border-border bg-surface/85 px-4 backdrop-blur-md supports-[backdrop-filter]:bg-surface/70 lg:px-6">
      <Button
        variant="ghost"
        size="icon-sm"
        className="lg:hidden"
        aria-label="Open navigation"
        onClick={onOpenNavigation}
      >
        <Menu />
      </Button>
      <Breadcrumbs />
      <div className="ml-auto flex items-center gap-1.5">
        <button
          type="button"
          onClick={onOpenSearch}
          className="hidden h-8 w-64 items-center gap-2 rounded-md border border-border bg-surface-2/70 px-2.5 text-[0.8125rem] text-fg-subtle outline-none hover:border-border-strong hover:bg-surface-2 focus-visible:ring-2 focus-visible:ring-ring md:inline-flex"
        >
          <Search aria-hidden="true" className="size-3.5" />
          <span className="flex-1 text-left">Search or jump to…</span>
          <Kbd>Ctrl K</Kbd>
        </button>
        <Button
          variant="ghost"
          size="icon-sm"
          className="md:hidden"
          aria-label="Search or jump to"
          onClick={onOpenSearch}
        >
          <Search />
        </Button>
        <ThemeMenu />
        <UserMenu />
      </div>
    </header>
  );
}
