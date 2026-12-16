import type { ApiClient, Workspace } from "@research/api-client";
import { Button, Dialog, DialogContent, EmptyState, Spinner, toast } from "@research/ui";
import { useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { FileDown, FolderOpen } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from "react";
import { useLocation, useNavigate } from "react-router";

import { parseShellLocation } from "../components/shell/location";
import { unwrap } from "../lib/api";
import { plural } from "../lib/format";
import { paths } from "../routes";
import { useServer } from "../server/server";
import { browserStore, useSession, type KeyValueStore } from "../session";
import { REJECTED_REASON, type DesktopBridge, type DroppedFiles, type PickedFile } from "./bridge";
import { useDesktop, useDesktopEvent } from "./context";
import { lastRouteKey, restorable, useDropTarget, useImportQueue } from "./services";

/** Gives back the handles of files that will not be read. */
function forget(bridge: DesktopBridge, files: PickedFile[] | null) {
  if (files?.length) {
    void bridge.importDiscard(files.map((file) => file.token)).catch(() => undefined);
  }
}

/** Whether the signed-in person may add papers to a workspace (the API checks again). */
async function canAddPapers(
  queryClient: QueryClient,
  api: ApiClient,
  subject: string,
  workspaceId: string,
): Promise<{ allowed: boolean; name: string }> {
  const [me, workspace] = await Promise.all([
    queryClient.fetchQuery({
      queryKey: ["me", subject],
      queryFn: () => unwrap(api.GET("/api/v1/me")),
      staleTime: 5 * 60_000,
    }),
    queryClient.fetchQuery({
      queryKey: ["w", workspaceId],
      queryFn: () =>
        unwrap(
          api.GET("/api/v1/workspaces/{workspace_id}", {
            params: { path: { workspace_id: workspaceId } },
          }),
        ),
      staleTime: 5 * 60_000,
    }),
  ]);
  const role = me.roles.find(
    (assignment) => assignment.organization_id === workspace.organization_id,
  );
  return {
    allowed: role?.permissions.includes("write_library") ?? false,
    name: workspace.name,
  };
}

/** What waits for the person to choose a workspace. */
type Pending = { kind: "pick" } | { kind: "dropped"; files: PickedFile[] };

/**
 * A second request while the workspace chooser is open: dropped files join those already
 * waiting, and a menu import does not replace them.
 */
function merge(current: Pending | null, next: Pending): Pending {
  if (current?.kind !== "dropped") return next;
  if (next.kind === "dropped") return { kind: "dropped", files: [...current.files, ...next.files] };
  return current;
}

function WorkspaceChooser({
  open,
  onChoose,
  onCancel,
}: {
  open: boolean;
  onChoose: (workspace: Workspace) => void;
  onCancel: () => void;
}) {
  const api = useSession().api;
  const workspaces = useQuery({
    queryKey: ["workspaces"],
    queryFn: () => unwrap(api.GET("/api/v1/workspaces")),
    staleTime: 60_000,
    enabled: open,
  });
  return (
    <Dialog open={open} onOpenChange={(next) => !next && onCancel()}>
      <DialogContent
        title="Import into which workspace?"
        description="The papers are added to the workspace's library."
        size="sm"
      >
        {workspaces.isPending ? (
          <p className="m-0 flex items-center gap-2 text-sm text-fg-muted">
            <Spinner />
            Loading workspaces…
          </p>
        ) : workspaces.data?.items.length ? (
          <ul className="m-0 grid list-none gap-1.5 p-0">
            {workspaces.data.items.map((workspace) => (
              <li key={workspace.id}>
                <Button className="w-full justify-start" onClick={() => onChoose(workspace)}>
                  <FolderOpen />
                  {workspace.name}
                </Button>
              </li>
            ))}
          </ul>
        ) : (
          <EmptyState title="No workspace yet" icon={FolderOpen}>
            <p>Create a workspace first, then import papers into it.</p>
          </EmptyState>
        )}
      </DialogContent>
    </Dialog>
  );
}

/**
 * Desktop features that need the signed-in session and the router: importing from the menu
 * or by dropping files on the window, signing out from the menu, and reopening the last page.
 * Renders nothing in the browser.
 */
export function DesktopWorkspace({ store = browserStore }: { store?: KeyValueStore }) {
  const bridge = useDesktop();
  const { subject } = useSession();
  // The last page is reopened once per start, whoever signs in.
  const restored = useRef(false);
  if (!bridge) return null;
  // Mounted afresh for each identity, so nothing picked or dropped for one person can reach
  // the next.
  return (
    <DesktopWorkspaceIn key={subject ?? ""} bridge={bridge} store={store} restoredRef={restored} />
  );
}

function DesktopWorkspaceIn({
  bridge,
  store,
  restoredRef,
}: {
  bridge: DesktopBridge;
  store: KeyValueStore;
  restoredRef: RefObject<boolean>;
}) {
  const session = useSession();
  const server = useServer();
  const queue = useImportQueue();
  const dropTarget = useDropTarget();
  const queryClient = useQueryClient();
  const location = useLocation();
  const navigate = useNavigate();
  const [hovering, setHovering] = useState(false);
  const [pending, setPending] = useState<Pending | null>(null);
  const { workspaceId } = parseShellLocation(location.pathname);
  const key = server ? lastRouteKey(server.origin) : null;

  // Whether this identity is still the one signed in, for work that waited (the chooser).
  const alive = useRef(false);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  // While mounted, dropped files are this component's to handle.
  useEffect(() => dropTarget?.attach(), [dropTarget]);

  // Dropped files still waiting for a workspace are given back when this identity goes.
  const pendingRef = useRef<Pending | null>(null);
  useLayoutEffect(() => {
    pendingRef.current = pending;
  });
  useEffect(
    () => () => {
      const waiting = pendingRef.current;
      if (waiting?.kind === "dropped") forget(bridge, waiting.files);
    },
    [bridge],
  );

  // Reopen the page last shown for this server, once, when the app starts on the home page.
  useEffect(() => {
    if (restoredRef.current || !key) return;
    restoredRef.current = true;
    if (location.pathname !== "/" || location.search) return;
    const last = store.get(key);
    if (restorable(last) && last !== "/") navigate(last, { replace: true });
  }, [key, location.pathname, location.search, navigate, restoredRef, store]);

  useEffect(() => {
    if (!key || !session.subject) return;
    const path = location.pathname + location.search;
    if (restorable(path)) store.set(key, path);
  }, [key, location.pathname, location.search, session.subject, store]);

  async function importInto(target: string, files: PickedFile[] | null) {
    if (!session.subject || !queue || !alive.current) {
      forget(bridge, files);
      return;
    }
    let access: { allowed: boolean; name: string };
    try {
      access = await canAddPapers(queryClient, session.api, session.subject, target);
    } catch {
      access = { allowed: false, name: "this workspace" };
    }
    if (!alive.current) {
      forget(bridge, files);
      return;
    }
    if (!access.allowed) {
      forget(bridge, files);
      toast.error(`You can't add papers to ${access.name}`, {
        description: "Ask a workspace owner to give you a role that can add papers.",
      });
      return;
    }
    let chosen = files;
    if (!chosen) {
      try {
        chosen = await bridge.importPickPdfs();
      } catch (error) {
        toast.error("The file chooser could not open", {
          description: error instanceof Error ? error.message : undefined,
        });
        return;
      }
    }
    // The person may have signed out, or the session ended, while the chooser was open.
    if (!alive.current) {
      forget(bridge, chosen);
      return;
    }
    if (chosen.length === 0) return;
    queue.add(target, chosen);
    if (location.pathname !== paths.library(target)) navigate(paths.library(target));
  }

  function start(next: Pending) {
    if (!session.subject) {
      if (next.kind === "dropped") forget(bridge, next.files);
      toast.info("Sign in to import papers");
      return;
    }
    const files = next.kind === "dropped" ? next.files : null;
    if (workspaceId) void importInto(workspaceId, files);
    else setPending((current) => merge(current, next));
  }

  function reportRejected(rejected: DroppedFiles["rejected"]) {
    if (rejected.length === 0) return;
    toast.warning(`${plural(rejected.length, "file was", "files were")} not imported`, {
      description: rejected
        .map(({ name, reason }) => `${name}: ${REJECTED_REASON[reason] ?? reason}`)
        .join("; "),
    });
  }

  useDesktopEvent("menu://action", (action) => {
    if (action === "import") start({ kind: "pick" });
    else if (action === "sign_out" && session.subject) session.signOut();
  });
  useDesktopEvent("import://hover", ({ active }) => setHovering(active));
  useDesktopEvent("import://dropped", ({ accepted, rejected }) => {
    setHovering(false);
    reportRejected(rejected);
    if (accepted.length > 0) start({ kind: "dropped", files: accepted });
  });

  function cancelChoice() {
    if (pending?.kind === "dropped") forget(bridge, pending.files);
    setPending(null);
  }

  function choose(workspace: Workspace) {
    const waiting = pending;
    setPending(null);
    if (waiting) void importInto(workspace.id, waiting.kind === "dropped" ? waiting.files : null);
  }

  const workspaceName = workspaceId
    ? queryClient.getQueryData<Workspace>(["w", workspaceId])?.name
    : undefined;

  return (
    <>
      {hovering ? (
        <div
          role="status"
          aria-live="polite"
          className="pointer-events-none fixed inset-0 z-[60] flex items-center justify-center bg-background/70 p-6 backdrop-blur-sm"
        >
          <div className="flex max-w-md flex-col items-center gap-3 rounded-2xl border-2 border-dashed border-accent bg-surface px-10 py-9 text-center shadow-pop">
            <span className="inline-flex size-12 items-center justify-center rounded-full bg-accent-soft text-accent">
              <FileDown className="size-6" aria-hidden="true" />
            </span>
            <p className="m-0 text-base font-semibold text-fg">
              {!session.subject
                ? "Sign in first to import papers"
                : workspaceName
                  ? `Drop PDFs to add them to ${workspaceName}`
                  : "Drop PDFs to import them"}
            </p>
            <p className="m-0 text-[0.8125rem] text-fg-muted">
              Only PDF files are imported. Each one is checked, read and indexed.
            </p>
          </div>
        </div>
      ) : null}
      <WorkspaceChooser open={pending !== null} onChoose={choose} onCancel={cancelChoice} />
    </>
  );
}
