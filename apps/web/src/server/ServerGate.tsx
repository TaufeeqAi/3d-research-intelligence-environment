import { Button, Field, Input, Notice, Spinner, Toaster } from "@research/ui";
import { ArrowLeftRight, Download, RefreshCw, RotateCw, Server } from "lucide-react";
import { useEffect, useState, type FormEvent, type ReactNode } from "react";

import { AuthLayout } from "../components/AuthLayout";
import { desktopMessage, updateProblem, type DesktopBridge } from "../desktop/bridge";
import { useDesktop } from "../desktop/context";
import { progressText, useUpdates } from "../desktop/updates";
import { useTheme } from "../lib/theme";
import { checkServer, ServerContext, type ServerCheck, type ServerInfo } from "./server";
import { SUPPORTED_API_VERSIONS } from "./versions";

const CONNECT_MESSAGES: Record<string, string> = {
  invalid_address: "That is not a server address. Use the form https://research.example.org.",
  insecure_address:
    "Use https:// for a server on another computer. Plain http:// is allowed only for a server on this computer (127.0.0.1 or localhost).",
  storage_failed: "The address could not be saved.",
};

function connectProblem(error: unknown): string {
  return desktopMessage(error, CONNECT_MESSAGES, "The address could not be saved.");
}

/** A screen shown before the app can start: the brand panel, the message, and toasts. */
function GateScreen({ children }: { children: ReactNode }) {
  const { resolved } = useTheme();
  return (
    <main id="main" className="outline-none">
      <AuthLayout>{children}</AuthLayout>
      <Toaster theme={resolved} />
    </main>
  );
}

function ConnectScreen({
  bridge,
  current,
  problem: initialProblem,
  onCancel,
}: {
  bridge: DesktopBridge;
  current: string | null;
  problem: string | null;
  onCancel?: () => void;
}) {
  const [value, setValue] = useState(current ?? "");
  const [pending, setPending] = useState(false);
  const [problem, setProblem] = useState<string | null>(initialProblem);

  async function submit(event: FormEvent) {
    event.preventDefault();
    // Rust adds https:// (or http:// for this computer) when no scheme is typed.
    const address = value.trim();
    if (!address) return;
    setPending(true);
    setProblem(null);
    try {
      // Stores the server and restarts the app with it.
      await bridge.serverSet(address);
    } catch (error) {
      setProblem(connectProblem(error));
      setPending(false);
    }
  }

  return (
    <GateScreen>
      <h1>Connect to a server</h1>
      <p className="mt-1.5 text-fg-muted">
        Enter the address of your Research Intelligence server. Your administrator can tell you what
        it is.
      </p>
      <form className="mt-8 grid gap-4" onSubmit={(event) => void submit(event)} noValidate>
        <Field
          label="Server address"
          hint="For example research.example.org, or 127.0.0.1:8000 for a server on this computer."
          error={problem ?? undefined}
        >
          <Input
            name="server"
            inputMode="url"
            autoComplete="url"
            autoFocus
            spellCheck={false}
            placeholder="https://research.example.org"
            value={value}
            onChange={(event) => {
              setValue(event.target.value);
              setProblem(null);
            }}
            required
          />
        </Field>
        <Button type="submit" variant="primary" size="lg" disabled={pending || !value.trim()}>
          {pending ? <Spinner /> : <Server />}
          {pending ? "Connecting…" : "Connect"}
        </Button>
        {onCancel ? (
          <Button type="button" variant="ghost" onClick={onCancel} disabled={pending}>
            Cancel
          </Button>
        ) : null}
      </form>
      <p className="mt-8 text-xs text-fg-subtle">
        The app talks only to the server you enter here. Changing it later restarts the app.
      </p>
    </GateScreen>
  );
}

/** Check for, download and install a newer desktop version from a server screen. */
function UpdateControls() {
  const updates = useUpdates();
  const [checked, setChecked] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  if (!updates) return null;
  const { available, checking, installing, progress } = updates;

  async function check() {
    setProblem(null);
    try {
      await updates!.check();
      setChecked(true);
    } catch (error) {
      setProblem(updateProblem(error));
    }
  }

  return (
    <div className="grid gap-3" aria-live="polite">
      {available ? (
        <Button
          variant="primary"
          size="lg"
          onClick={() => void updates.install()}
          disabled={installing}
        >
          {installing ? <Spinner /> : <Download />}
          {installing ? progressText(progress) : `Install version ${available.version}`}
        </Button>
      ) : (
        <Button variant="primary" size="lg" onClick={() => void check()} disabled={checking}>
          {checking ? <Spinner /> : <RefreshCw />}
          Check for updates
        </Button>
      )}
      {checked && !available ? (
        <Notice tone="info" title="No newer version yet">
          Ask your administrator when a version that works with this server will be available.
        </Notice>
      ) : null}
      {problem || updates.problem ? (
        <Notice tone="error" title="The update did not work">
          {problem ?? updates.problem}
        </Notice>
      ) : null}
    </div>
  );
}

function StatusScreen({
  title,
  children,
  actions,
}: {
  title: string;
  children: ReactNode;
  actions: ReactNode;
}) {
  return (
    <GateScreen>
      <h1>{title}</h1>
      <div className="mt-2 grid gap-2 text-fg-muted [&_p]:m-0">{children}</div>
      <div className="mt-8 grid gap-3">{actions}</div>
    </GateScreen>
  );
}

/**
 * Nothing below renders until the server is known to be usable (desktop.md §1). The desktop
 * app asks for an address first; both the desktop app and the browser refuse a server whose
 * API version this build does not speak, and the desktop app one that needs a newer app.
 */
export function ServerGate({
  baseUrl,
  fetch,
  children,
}: {
  baseUrl: string;
  fetch?: typeof globalThis.fetch;
  children: (server: ServerInfo) => ReactNode;
}) {
  const bridge = useDesktop();
  const [attempt, setAttempt] = useState(0);
  const [check, setCheck] = useState<ServerCheck | null>(null);
  const [changing, setChanging] = useState(false);

  useEffect(() => {
    let active = true;
    checkServer({ bridge, baseUrl, fetch }).then(
      (result) => {
        if (active) setCheck(result);
      },
      (error: unknown) => {
        if (active) {
          setCheck({
            kind: "unreachable",
            origin: baseUrl || window.location.origin,
            detail: error instanceof Error ? error.message : "The server could not be checked.",
          });
        }
      },
    );
    return () => {
      active = false;
    };
  }, [attempt, baseUrl, bridge, fetch]);

  function retry() {
    setCheck(null);
    setAttempt((value) => value + 1);
  }

  if (check === null) {
    return (
      <main
        id="main"
        className="flex min-h-screen items-center justify-center gap-2 text-sm text-fg-muted"
        aria-live="polite"
      >
        <Spinner />
        Connecting to the server…
      </main>
    );
  }

  if (check.kind === "ready") {
    return (
      <ServerContext.Provider value={check.server}>{children(check.server)}</ServerContext.Provider>
    );
  }

  if (bridge && (check.kind === "connect" || changing)) {
    return (
      <ConnectScreen
        bridge={bridge}
        current={check.kind === "connect" ? check.current : check.origin}
        problem={check.kind === "connect" ? check.problem : null}
        onCancel={check.kind === "connect" ? undefined : () => setChanging(false)}
      />
    );
  }

  const changeServer = bridge ? (
    <Button size="lg" onClick={() => setChanging(true)}>
      <ArrowLeftRight />
      Change server
    </Button>
  ) : null;

  if (check.kind === "unsupported") {
    return (
      <StatusScreen
        title="This server needs a different version of the app"
        actions={
          bridge ? (
            <>
              <UpdateControls />
              {changeServer}
            </>
          ) : (
            <Button variant="primary" size="lg" onClick={() => window.location.reload()}>
              <RotateCw />
              Reload
            </Button>
          )
        }
      >
        <p>
          The server at <span className="break-all text-fg">{check.origin}</span> uses API version{" "}
          {check.meta.api_version}; this app works with version{" "}
          {SUPPORTED_API_VERSIONS.join(" or ")}.
        </p>
        {bridge ? null : <p>Reloading picks up the version of the app the server now serves.</p>}
      </StatusScreen>
    );
  }

  if (check.kind === "outdated") {
    return (
      <StatusScreen
        title="Update the app to connect"
        actions={
          <>
            <UpdateControls />
            {changeServer}
          </>
        }
      >
        <p>
          <span className="break-all text-fg">{check.origin}</span> needs version{" "}
          {check.meta.min_desktop_version} or newer of the desktop app. This is version{" "}
          {check.app.version}.
        </p>
      </StatusScreen>
    );
  }

  // Unreachable (a "connect" result cannot reach here without a bridge).
  return (
    <StatusScreen
      title="Can't reach the server"
      actions={
        <>
          <Button variant="primary" size="lg" onClick={retry}>
            <RotateCw />
            Retry
          </Button>
          {changeServer}
        </>
      }
    >
      <p role="alert">{check.kind === "unreachable" ? check.detail : "The server is not set."}</p>
    </StatusScreen>
  );
}
