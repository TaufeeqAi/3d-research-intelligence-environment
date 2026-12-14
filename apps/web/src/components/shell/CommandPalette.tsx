import {
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
  CommandLoading,
  CommandSeparator,
} from "@research/ui";
import { useQuery } from "@tanstack/react-query";
import {
  Clock,
  FileText,
  FolderOpen,
  FolderPlus,
  Gauge,
  KeyRound,
  LayoutGrid,
  LogOut,
  Moon,
  Network,
  Orbit,
  ScanSearch,
  Shapes,
  Sun,
  Upload,
  type LucideIcon,
} from "lucide-react";
import { useEffect } from "react";
import { useNavigate } from "react-router";

import { useProjects } from "../../features/projects/hooks";
import { unwrap } from "../../lib/api";
import { useWorkspaces } from "../../lib/hooks";
import { useTheme } from "../../lib/theme";
import { paths } from "../../routes";
import { useApi, useSession } from "../../session";
import { useShellLocation } from "./location";
import { WORKSPACE_SECTIONS } from "./navigation";

/** How many papers the palette loads to search by title. */
const PAPER_LIMIT = 200;

/** The views of the research map, each one command away. */
const MAP_VIEWS: { view: string; label: string; icon: LucideIcon; keywords: string[] }[] = [
  {
    view: "galaxy",
    label: "Open research map",
    icon: Orbit,
    keywords: ["3d", "galaxy", "communities"],
  },
  {
    view: "relations",
    label: "Map: relations around a node",
    icon: Network,
    keywords: ["neighbours", "links"],
  },
  {
    view: "timeline",
    label: "Map: research timeline",
    icon: Clock,
    keywords: ["years", "history"],
  },
  {
    view: "semantic",
    label: "Map: semantic map",
    icon: Shapes,
    keywords: ["similar", "words", "topics"],
  },
  {
    view: "evidence",
    label: "Map: evidence canvas",
    icon: ScanSearch,
    keywords: ["quotes", "passages", "spans"],
  },
];

function WorkspaceCommands({ workspaceId, go }: { workspaceId: string; go: (to: string) => void }) {
  const api = useApi();
  const projects = useProjects(workspaceId);
  const papers = useQuery({
    queryKey: ["w", workspaceId, "palette-papers"],
    staleTime: 60_000,
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/papers", {
          params: { path: { workspace_id: workspaceId }, query: { limit: PAPER_LIMIT } },
        }),
      ),
  });

  return (
    <>
      <CommandGroup heading="Go to">
        {WORKSPACE_SECTIONS.map((section) => (
          <CommandItem
            key={section.segment}
            value={`go ${section.label}`}
            keywords={section.keywords}
            onSelect={() => go(section.to(workspaceId))}
          >
            <section.icon />
            {section.label}
          </CommandItem>
        ))}
      </CommandGroup>
      <CommandGroup heading="Actions">
        <CommandItem
          value="upload papers"
          keywords={["pdf", "import", "add"]}
          onSelect={() => go(paths.library(workspaceId))}
        >
          <Upload />
          Upload papers
        </CommandItem>
        <CommandItem
          value="add a provider key"
          keywords={["api key", "model", "llm", "groq", "openrouter", "anthropic", "openai"]}
          onSelect={() => go(paths.aiSettings(workspaceId))}
        >
          <KeyRound />
          Add a provider key
        </CommandItem>
        <CommandItem
          value="new project"
          keywords={["create"]}
          onSelect={() => go(paths.projects(workspaceId))}
        >
          <FolderPlus />
          New project
        </CommandItem>
      </CommandGroup>
      <CommandGroup heading="Research map">
        {MAP_VIEWS.map((item) => (
          <CommandItem
            key={item.view}
            value={`research map ${item.label}`}
            keywords={["visualization", "graph", ...item.keywords]}
            onSelect={() =>
              go(paths.map(workspaceId, item.view === "galaxy" ? {} : { view: item.view }))
            }
          >
            <item.icon />
            {item.label}
          </CommandItem>
        ))}
      </CommandGroup>
      {projects.data?.items.length ? (
        <CommandGroup heading="Projects">
          {projects.data.items.map((project) => (
            <CommandItem
              key={project.id}
              value={`project ${project.name} ${project.id}`}
              keywords={[project.research_focus ?? ""]}
              onSelect={() => go(paths.project(workspaceId, project.id))}
            >
              <FolderOpen />
              <span className="truncate">{project.name}</span>
            </CommandItem>
          ))}
        </CommandGroup>
      ) : null}
      <CommandGroup heading="Papers">
        {papers.isPending ? <CommandLoading>Loading papers…</CommandLoading> : null}
        {(papers.data?.items ?? []).map((paper) => (
          <CommandItem
            key={paper.id}
            value={`paper ${paper.title} ${paper.id}`}
            keywords={paper.identifiers.map((identifier) => identifier.value)}
            onSelect={() => go(paths.paper(workspaceId, paper.id))}
          >
            <FileText />
            <span className="truncate">{paper.title}</span>
            {paper.year ? (
              <span className="ml-auto shrink-0 text-xs text-fg-subtle">{paper.year}</span>
            ) : null}
          </CommandItem>
        ))}
      </CommandGroup>
    </>
  );
}

/** Search for places, projects and papers, and run common actions, from the keyboard. */
export function CommandPalette({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const navigate = useNavigate();
  const { workspaceId } = useShellLocation();
  const workspaces = useWorkspaces();
  const { resolved, setPreference } = useTheme();
  const { signOut } = useSession();

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        onOpenChange(!open);
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onOpenChange, open]);

  function go(to: string) {
    onOpenChange(false);
    void navigate(to);
  }

  function run(action: () => void) {
    onOpenChange(false);
    action();
  }

  return (
    <CommandDialog open={open} onOpenChange={onOpenChange} label="Search or jump to">
      <CommandInput placeholder="Search pages, projects, papers and actions…" />
      <CommandList>
        <CommandEmpty>Nothing matches. Try a paper title or a section name.</CommandEmpty>
        {open && workspaceId ? <WorkspaceCommands workspaceId={workspaceId} go={go} /> : null}
        {workspaces.data?.items.length ? (
          <CommandGroup heading="Workspaces">
            {workspaces.data.items.map((workspace) => (
              <CommandItem
                key={workspace.id}
                value={`workspace ${workspace.name} ${workspace.id}`}
                onSelect={() => go(paths.overview(workspace.id))}
              >
                <LayoutGrid />
                {workspace.name}
              </CommandItem>
            ))}
          </CommandGroup>
        ) : null}
        <CommandSeparator />
        <CommandGroup heading="General">
          <CommandItem
            value="toggle theme"
            keywords={["dark", "light", "appearance"]}
            onSelect={() => run(() => setPreference(resolved === "dark" ? "light" : "dark"))}
          >
            {resolved === "dark" ? <Sun /> : <Moon />}
            Switch to {resolved === "dark" ? "light" : "dark"} theme
          </CommandItem>
          <CommandItem
            value="system status"
            keywords={["health"]}
            onSelect={() => go(paths.system())}
          >
            <Gauge />
            System status
          </CommandItem>
          <CommandItem value="sign out" keywords={["log out"]} onSelect={() => run(signOut)}>
            <LogOut />
            Sign out
          </CommandItem>
        </CommandGroup>
      </CommandList>
    </CommandDialog>
  );
}
