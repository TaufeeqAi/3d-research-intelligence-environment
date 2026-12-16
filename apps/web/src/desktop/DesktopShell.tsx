import { Button, Dialog, DialogContent, Progress, Spinner, Textarea, toast } from "@research/ui";
import { CircleAlert, Download, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import {
  updateProblem,
  type AppInfo,
  type DesktopBridge,
  type UpdateInfo,
  type UpdateProgress,
} from "./bridge";
import { useDesktop, useDesktopEvent } from "./context";
import { createDropTarget, DropTargetContext } from "./services";
import { describeError, rateLimiter, redact } from "./redact";
import { progressText, UpdatesContext, useUpdates, type Updates } from "./updates";

const PLATFORM: Record<AppInfo["platform"], string> = {
  windows: "Windows",
  macos: "macOS",
  linux: "Linux",
};

function message(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong.";
}

/** A floating card at the bottom left, clear of the toasts at the bottom right. */
function FloatingCard({
  icon,
  title,
  children,
  onClose,
  label,
}: {
  icon: ReactNode;
  title: string;
  children: ReactNode;
  onClose?: () => void;
  label: string;
}) {
  return (
    <section
      aria-label={label}
      className="pointer-events-auto w-[22rem] max-w-[calc(100vw-2rem)] rounded-xl border border-border bg-surface p-4 text-sm shadow-pop animate-pop-in"
    >
      <div className="flex items-start gap-3">
        <span className="mt-0.5 shrink-0 text-accent">{icon}</span>
        <div className="min-w-0 flex-1">
          <p className="m-0 font-semibold text-fg">{title}</p>
          <div className="mt-1 text-[0.8125rem] text-fg-muted">{children}</div>
        </div>
        {onClose ? (
          <button
            type="button"
            onClick={onClose}
            aria-label="Dismiss"
            className="-mt-1 -mr-1 inline-flex size-7 shrink-0 items-center justify-center rounded-md text-fg-subtle hover:bg-surface-2 hover:text-fg"
          >
            <X className="size-4" />
          </button>
        ) : null}
      </div>
    </section>
  );
}

function UpdateNotice() {
  const updates = useUpdates();
  if (!updates?.available) return null;
  const { available, installing, progress, problem } = updates;
  return (
    <FloatingCard
      label="Update"
      icon={<Download className="size-4" />}
      title={`Version ${available.version} is ready`}
      onClose={installing ? undefined : updates.dismiss}
    >
      {installing ? (
        <div className="grid gap-2" aria-live="polite">
          <p className="m-0">{progressText(progress)} The app restarts when it is installed.</p>
          <Progress
            label="Update download"
            value={progress?.total ? progress.downloaded / progress.total : 0}
          />
        </div>
      ) : (
        <div className="grid gap-3">
          {available.notes ? (
            <p className="m-0 line-clamp-3 whitespace-pre-line">{available.notes}</p>
          ) : (
            <p className="m-0">Restart to install it. Your work on the server is kept.</p>
          )}
          {problem ? (
            <p className="m-0 text-danger" role="alert">
              {problem}
            </p>
          ) : null}
          <div className="flex gap-2">
            <Button variant="primary" size="sm" onClick={() => void updates.install()}>
              {problem ? "Try again" : "Restart to update"}
            </Button>
            <Button variant="ghost" size="sm" onClick={updates.dismiss}>
              Later
            </Button>
          </div>
        </div>
      )}
    </FloatingCard>
  );
}

/**
 * Native integration that does not need a server: the update notice, the crash notice, the
 * About, diagnostics and switch-server menu items, and error forwarding to the app log.
 * In the browser it renders its children only.
 */
export function DesktopShell({ children }: { children: ReactNode }) {
  const bridge = useDesktop();
  if (!bridge) return <>{children}</>;
  return <DesktopShellIn bridge={bridge}>{children}</DesktopShellIn>;
}

function DesktopShellIn({ bridge, children }: { bridge: DesktopBridge; children: ReactNode }) {
  const [app, setApp] = useState<AppInfo | null>(null);
  const [available, setAvailable] = useState<UpdateInfo | null>(null);
  const [checking, setChecking] = useState(false);
  const [installing, setInstalling] = useState(false);
  const [progress, setProgress] = useState<UpdateProgress | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [aboutOpen, setAboutOpen] = useState(false);
  const [switchOpen, setSwitchOpen] = useState(false);
  const [switching, setSwitching] = useState(false);
  const [recovered, setRecovered] = useState(false);
  const [diagnosticsText, setDiagnosticsText] = useState<string | null>(null);
  // The crash notice comes as an event and again in app_info; it is shown once.
  const recoveredShown = useRef(false);
  const showRecovered = useCallback((crashed: boolean | undefined) => {
    if (!crashed || recoveredShown.current) return;
    recoveredShown.current = true;
    setRecovered(true);
  }, []);

  useEffect(() => {
    let active = true;
    bridge.appInfo().then(
      (info) => {
        if (!active) return;
        setApp(info);
        showRecovered(info.recovered?.crashed);
      },
      () => undefined,
    );
    return () => {
      active = false;
    };
  }, [bridge, showRecovered]);

  // Uncaught errors go to the app log, redacted and rate limited, for "Copy diagnostics".
  useEffect(() => {
    const allow = rateLimiter(10, 60_000);
    const send = (text: string) => {
      if (allow()) void bridge.logEvent("error", redact(text)).catch(() => undefined);
    };
    const onError = (event: ErrorEvent) => send(describeError(event.error ?? event.message));
    const onRejection = (event: PromiseRejectionEvent) =>
      send(`Unhandled rejection: ${describeError(event.reason)}`);
    window.addEventListener("error", onError);
    window.addEventListener("unhandledrejection", onRejection);
    return () => {
      window.removeEventListener("error", onError);
      window.removeEventListener("unhandledrejection", onRejection);
    };
  }, [bridge]);

  const check = useCallback(async () => {
    setChecking(true);
    try {
      const info = await bridge.updateCheck();
      setAvailable(info);
      return info;
    } finally {
      setChecking(false);
    }
  }, [bridge]);

  const install = useCallback(async () => {
    setInstalling(true);
    setProgress(null);
    setProblem(null);
    try {
      // Resolves only if the app did not restart.
      await bridge.updateInstall();
    } catch (error) {
      setProblem(updateProblem(error));
    } finally {
      setInstalling(false);
    }
  }, [bridge]);

  const updates = useMemo<Updates>(
    () => ({
      available,
      checking,
      installing,
      progress,
      problem,
      check,
      install,
      dismiss: () => setAvailable(null),
    }),
    [available, check, checking, install, installing, problem, progress],
  );

  const copyDiagnostics = useCallback(async () => {
    let text: string;
    try {
      text = await bridge.diagnostics();
    } catch (error) {
      toast.error("Diagnostics could not be gathered", { description: message(error) });
      return;
    }
    try {
      await navigator.clipboard.writeText(text);
      toast.success("Diagnostics copied", {
        description:
          "Paste them into your message to support. They hold no passwords, tokens or document text.",
      });
    } catch {
      // Without clipboard access, show the text to copy by hand.
      setDiagnosticsText(text);
    }
  }, [bridge]);

  const checkFromMenu = useCallback(() => {
    check().then(
      (info) => {
        if (!info) {
          toast.success("You're up to date", {
            description: app ? `Version ${app.version} is the latest.` : undefined,
          });
        }
      },
      (error: unknown) =>
        toast.error("Could not check for updates", { description: updateProblem(error) }),
    );
  }, [app, check]);

  useDesktopEvent("menu://action", (action) => {
    if (action === "about") setAboutOpen(true);
    else if (action === "copy_diagnostics") void copyDiagnostics();
    else if (action === "check_updates") checkFromMenu();
    else if (action === "switch_server") setSwitchOpen(true);
  });
  useDesktopEvent("update://available", (info) => setAvailable(info));
  useDesktopEvent("update://progress", (next) => setProgress(next));
  useDesktopEvent("app://recovered", ({ crashed }) => showRecovered(crashed));

  // Files dropped while no signed-in workspace can take them (the Connect page, a server that
  // cannot be reached, start-up): their handles are given back.
  const [dropTarget] = useState(createDropTarget);
  useDesktopEvent("import://dropped", ({ accepted }) => {
    if (dropTarget.attached() || accepted.length === 0) return;
    void bridge.importDiscard(accepted.map((file) => file.token)).catch(() => undefined);
    toast.info("Papers can be imported once the app is connected and you are signed in");
  });

  async function switchServer() {
    setSwitching(true);
    try {
      // Restarts the app on the Connect page.
      await bridge.serverClear();
    } catch (error) {
      toast.error("Could not switch servers", { description: message(error) });
    } finally {
      setSwitching(false);
    }
  }

  return (
    <UpdatesContext.Provider value={updates}>
      <DropTargetContext.Provider value={dropTarget}>{children}</DropTargetContext.Provider>

      <div className="pointer-events-none fixed bottom-4 left-4 z-50 grid gap-3">
        {recovered ? (
          <FloatingCard
            label="Unexpected exit"
            icon={<CircleAlert className="size-4 text-warning" />}
            title="The app closed unexpectedly last time"
            onClose={() => setRecovered(false)}
          >
            <p className="m-0">
              If it happens again, copy the diagnostics and send them to your support contact.
            </p>
            <div className="mt-3">
              <Button size="sm" onClick={() => void copyDiagnostics()}>
                Copy diagnostics
              </Button>
            </div>
          </FloatingCard>
        ) : null}
        <UpdateNotice />
      </div>

      <Dialog open={aboutOpen} onOpenChange={setAboutOpen}>
        <DialogContent
          title="About Research Intelligence"
          size="sm"
          footer={
            <>
              <Button onClick={() => void copyDiagnostics()}>Copy diagnostics</Button>
              <Button variant="primary" onClick={checkFromMenu} disabled={checking}>
                {checking ? <Spinner /> : null}
                Check for updates
              </Button>
            </>
          }
        >
          <dl className="m-0 grid grid-cols-[auto_1fr] gap-x-6 gap-y-2 text-sm">
            <dt className="text-fg-muted">Version</dt>
            <dd className="m-0 text-fg">{app?.version ?? "…"}</dd>
            <dt className="text-fg-muted">System</dt>
            <dd className="m-0 text-fg">
              {app ? `${PLATFORM[app.platform] ?? app.platform} (${app.arch})` : "…"}
            </dd>
            <dt className="text-fg-muted">Server</dt>
            <dd className="m-0 break-all text-fg">{app?.server ?? "Not connected"}</dd>
          </dl>
        </DialogContent>
      </Dialog>

      <Dialog open={switchOpen} onOpenChange={(open) => !switching && setSwitchOpen(open)}>
        <DialogContent
          title="Connect to another server?"
          description="You will be signed out, and the app restarts on the Connect page."
          size="sm"
          footer={
            <>
              <Button onClick={() => setSwitchOpen(false)} disabled={switching}>
                Cancel
              </Button>
              <Button variant="primary" onClick={() => void switchServer()} disabled={switching}>
                {switching ? <Spinner /> : null}
                Switch server
              </Button>
            </>
          }
        >
          <p className="m-0 text-sm text-fg-muted">
            Connected now to <span className="break-all text-fg">{app?.server ?? "no server"}</span>
            .
          </p>
        </DialogContent>
      </Dialog>

      <Dialog
        open={diagnosticsText !== null}
        onOpenChange={(open) => !open && setDiagnosticsText(null)}
      >
        <DialogContent
          title="Diagnostics"
          description="The clipboard was not available. Select the text and copy it."
        >
          <Textarea
            readOnly
            aria-label="Diagnostics"
            className="h-64 font-mono text-xs"
            value={diagnosticsText ?? ""}
            onFocus={(event) => event.currentTarget.select()}
          />
        </DialogContent>
      </Dialog>
    </UpdatesContext.Provider>
  );
}
