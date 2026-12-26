import type { OidcSignIn } from "@research/api-client";
import { Button, Field, Input, Notice, Spinner } from "@research/ui";
import { ExternalLink, LogIn } from "lucide-react";
import { useRef, useState, type FormEvent } from "react";
import { Link, Navigate, useSearchParams } from "react-router";

import { NotRegisteredError, SessionEndedError } from "../../auth/common";
import { AuthLayout } from "../../components/AuthLayout";
import { DesktopError, desktopMessage } from "../../desktop/bridge";
import { ApiError, errorMessage } from "../../lib/api";
import { paths } from "../../routes";
import { safeNext, useSession, type SessionEnd } from "../../session";

function devSignInProblem(error: unknown, subject: string): string {
  if (error instanceof ApiError && error.status === 401) {
    return `No active user is registered with the subject “${subject}”. Check the spelling, or register the user with the create-tenant or add-user command.`;
  }
  return errorMessage(error);
}

function providerHost(method: OidcSignIn): string {
  try {
    return new URL(method.issuer).host;
  } catch {
    return method.issuer;
  }
}

function SessionKept({
  reason,
}: {
  reason: "provider_unreachable" | "credential_store_unavailable";
}) {
  const { resume } = useSession();
  const [pending, setPending] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function retry() {
    if (!resume) return;
    setPending(true);
    setProblem(null);
    try {
      await resume();
    } catch (error) {
      setProblem(error instanceof Error ? error.message : "The sign-in provider is still away.");
    } finally {
      setPending(false);
    }
  }

  return (
    <Notice
      tone="warning"
      className="mt-4"
      title={
        reason === "credential_store_unavailable"
          ? "Your saved sign-in could not be opened"
          : "The sign-in provider cannot be reached"
      }
      actions={
        resume ? (
          <Button size="sm" onClick={() => void retry()} disabled={pending}>
            {pending ? <Spinner /> : null}
            Try again
          </Button>
        ) : undefined
      }
    >
      <p>
        {reason === "credential_store_unavailable"
          ? "The system keychain is locked or refused access. Your session is kept: unlock the keychain, then try again."
          : "Your session is kept. Try again when your network connection is back."}
      </p>
      {problem ? <p className="mt-1 text-danger">{problem}</p> : null}
    </Notice>
  );
}

function EndedNotice({ ended }: { ended: SessionEnd | null }) {
  if (
    ended?.reason === "provider_unreachable" ||
    ended?.reason === "credential_store_unavailable"
  ) {
    return <SessionKept reason={ended.reason} />;
  }
  if (ended?.reason === "expired") {
    return (
      <Notice tone="warning" className="mt-4" title="Your session has ended">
        Sign in again to continue.
      </Notice>
    );
  }
  if (ended?.reason === "ended_by_server") {
    return (
      <Notice tone="warning" className="mt-4" title="You were signed out">
        Your sessions were ended, by you on another device or by an administrator. Sign in again to
        continue. If you did not expect this, tell an administrator.
      </Notice>
    );
  }
  if (ended?.reason === "signed_out_everywhere") {
    return (
      <Notice tone="success" className="mt-4" title="You are signed out everywhere">
        Every browser and device has to sign in again, this one too.
      </Notice>
    );
  }
  if (ended?.reason === "not_registered") {
    return (
      <Notice tone="error" className="mt-4" title="This account is not registered here">
        {ended.account ? `You signed in as ${ended.account}, but no` : "No"} active user on this
        server has that identity. Ask an administrator to add you, then sign in again.
      </Notice>
    );
  }
  return null;
}

function DevSignIn() {
  const { signIn } = useSession();
  const [value, setValue] = useState("");
  const [pending, setPending] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const candidate = value.trim();
    if (!candidate) return;
    setPending(true);
    setProblem(null);
    try {
      await signIn({ subject: candidate });
    } catch (error) {
      setProblem(devSignInProblem(error, candidate));
    } finally {
      setPending(false);
    }
  }

  return (
    <>
      <p className="mt-1.5 text-fg-muted">
        Development sign-in: enter the subject of a user registered with the create-tenant or
        add-user command.
      </p>

      <form className="mt-8 grid gap-4" onSubmit={(event) => void submit(event)} noValidate>
        <Field label="User subject" error={problem ?? undefined}>
          <Input
            name="subject"
            autoComplete="username"
            autoFocus
            placeholder="e.g. demo-admin"
            value={value}
            onChange={(event) => {
              setValue(event.target.value);
              setProblem(null);
            }}
            required
          />
        </Field>
        <Button type="submit" variant="primary" size="lg" disabled={pending || !value.trim()}>
          {pending ? "Signing in…" : "Sign in"}
        </Button>
      </form>

      <Notice tone="info" className="mt-8" title="Not for deployments">
        The API accepts this sign-in only in local, test and CI environments. A deployment signs in
        through its identity provider.
      </Notice>
    </>
  );
}

function BrowserOidcSignIn({ method, next }: { method: OidcSignIn; next: string }) {
  const { signIn } = useSession();
  const [pending, setPending] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function start() {
    setPending(true);
    setProblem(null);
    try {
      // The provider's page replaces this one.
      await signIn({ next });
    } catch {
      setProblem(`The sign-in page at ${providerHost(method)} could not be reached. Try again.`);
    } finally {
      // Back from the provider's page, the browser may show this page again as it was left.
      setPending(false);
    }
  }

  return (
    <>
      <p className="mt-1.5 text-fg-muted">
        Sign in with your organization&apos;s account at {providerHost(method)}.
      </p>
      <div className="mt-8 grid gap-3">
        <Button variant="primary" size="lg" onClick={() => void start()} disabled={pending}>
          {pending ? <Spinner /> : <LogIn />}
          {pending ? "Opening the sign-in page…" : "Sign in with your organization"}
        </Button>
        <div aria-live="polite">
          {problem ? (
            <Notice tone="error" title="Could not start signing in">
              {problem}
            </Notice>
          ) : null}
        </div>
      </div>
    </>
  );
}

const SIGN_IN_MESSAGES: Record<string, string> = {
  cancelled: "Sign-in was cancelled in the browser.",
  timed_out: "Nothing came back from the browser within 5 minutes. Try again.",
  provider_error: "The sign-in provider refused the request.",
  not_oidc:
    "This server no longer uses organization sign-in. Restart the app to load its current settings.",
  no_server: "No server is set. Restart the app and connect to a server.",
  server_unreachable:
    "The server could not be reached to start signing in. Check your connection and try again.",
  sign_in_failed: "The browser could not be opened for signing in.",
};

function desktopSignInProblem(error: unknown): string | null {
  // Said by the session's notice.
  if (error instanceof NotRegisteredError || error instanceof SessionEndedError) return null;
  if (error instanceof DesktopError) {
    return desktopMessage(error, SIGN_IN_MESSAGES, "Signing in did not work. Try again.");
  }
  return errorMessage(error);
}

function DesktopOidcSignIn({ method }: { method: OidcSignIn }) {
  const { signIn, cancelSignIn } = useSession();
  const [waiting, setWaiting] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  // Cancelling stops the sign-in in Rust; an answer still on its way is ignored.
  const attempt = useRef(0);

  async function start() {
    const mine = ++attempt.current;
    setWaiting(true);
    setProblem(null);
    try {
      await signIn();
    } catch (error) {
      if (attempt.current === mine) setProblem(desktopSignInProblem(error));
    } finally {
      if (attempt.current === mine) setWaiting(false);
    }
  }

  function cancel() {
    attempt.current += 1;
    setWaiting(false);
    cancelSignIn?.();
  }

  return (
    <>
      <p className="mt-1.5 text-fg-muted">
        Sign in with your organization&apos;s account at {providerHost(method)}. Your web browser
        opens for this; come back here when you are done.
      </p>
      <div className="mt-8 grid gap-3" aria-live="polite">
        {waiting ? (
          <div className="grid gap-3 rounded-lg border border-border bg-surface-2/60 p-4">
            <p className="m-0 flex items-center gap-2 text-sm font-medium text-fg">
              <Spinner />
              Waiting for you to finish signing in in your browser…
            </p>
            <p className="m-0 text-[0.8125rem] text-fg-muted">
              If no browser window opened, check your taskbar or dock.
            </p>
            <div>
              <Button variant="secondary" onClick={cancel}>
                Cancel
              </Button>
            </div>
          </div>
        ) : (
          <Button variant="primary" size="lg" onClick={() => void start()}>
            <ExternalLink />
            Sign in with your organization
          </Button>
        )}
        {problem ? (
          <Notice tone="error" title="Not signed in">
            {problem}
          </Notice>
        ) : null}
      </div>
    </>
  );
}

export function SignInPage() {
  const session = useSession();
  const [params] = useSearchParams();
  const next = safeNext(params.get("next"), paths.home());

  if (session.subject) return <Navigate to={next} replace />;

  const { method } = session;
  return (
    <AuthLayout
      aside={
        <Link to={paths.system()} className="text-[0.8125rem] text-fg-muted">
          System status
        </Link>
      }
    >
      <h1>Sign in</h1>
      <EndedNotice ended={session.ended} />
      {method.mode === "dev" ? (
        <DevSignIn />
      ) : session.client === "desktop" ? (
        <DesktopOidcSignIn method={method} />
      ) : (
        <BrowserOidcSignIn method={method} next={next} />
      )}
    </AuthLayout>
  );
}
