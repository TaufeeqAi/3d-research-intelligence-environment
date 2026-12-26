import { Notice, Spinner } from "@research/ui";
import { useEffect, useState } from "react";
import { Link, Navigate, useNavigate } from "react-router";

import { NotRegisteredError, SessionEndedError } from "../../auth/common";
import { AuthLayout } from "../../components/AuthLayout";
import { paths } from "../../routes";
import { useSession } from "../../session";

/**
 * Where the identity provider sends the browser back after signing in: the code is exchanged
 * for tokens, the API is asked who they belong to, and the person goes to the page they
 * wanted.
 */
export function AuthCallbackPage() {
  const { completeSignIn } = useSession();
  const navigate = useNavigate();
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    if (!completeSignIn) return;
    let active = true;
    completeSignIn().then(
      (next) => {
        if (active) navigate(next, { replace: true });
      },
      (error: unknown) => {
        if (!active) return;
        // The sign-in page says which account is not registered, or that the session was ended.
        if (error instanceof NotRegisteredError || error instanceof SessionEndedError) {
          navigate(paths.signIn(), { replace: true });
        } else setProblem(error instanceof Error ? error.message : "Signing in did not finish.");
      },
    );
    return () => {
      active = false;
    };
  }, [completeSignIn, navigate]);

  // Development sign-in and the desktop app have no callback to finish.
  if (!completeSignIn) return <Navigate to={paths.signIn()} replace />;

  return (
    <AuthLayout>
      <h1>Signing in</h1>
      <div aria-live="polite" className="mt-6">
        {problem ? (
          <Notice tone="error" title="Signing in did not finish">
            <p>{problem}</p>
            <p className="mt-2">
              <Link to={paths.signIn()}>Try again</Link>
            </p>
          </Notice>
        ) : (
          <p className="m-0 flex items-center gap-2 text-fg-muted">
            <Spinner />
            Finishing sign-in…
          </p>
        )}
      </div>
    </AuthLayout>
  );
}
