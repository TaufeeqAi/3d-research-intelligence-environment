import { useEffect } from "react";
import { Link, NavLink, Navigate, Outlet, useLocation } from "react-router";

import { isUnauthenticated } from "../lib/api";
import { useMe } from "../lib/hooks";
import { paths } from "../routes";
import { useSession } from "../session";

/** Pages that need a signed-in user; anyone else is sent to sign in and brought back. */
export function RequireSession() {
  const { subject, signOut } = useSession();
  const location = useLocation();
  const me = useMe();
  const expired = subject !== null && isUnauthenticated(me.error);

  useEffect(() => {
    if (expired) signOut();
  }, [expired, signOut]);

  if (subject === null || expired) {
    return <Navigate to={paths.signIn(location.pathname + location.search)} replace />;
  }
  return <Outlet />;
}

export function AppShell() {
  const { subject, signOut } = useSession();
  const me = useMe();

  return (
    <div className="shell">
      <a className="skip-link" href="#main">
        Skip to content
      </a>
      <header className="topbar">
        <Link to={paths.home()} className="topbar__brand">
          Research Intelligence
        </Link>
        <div className="topbar__user">
          <NavLink to={paths.system()}>System</NavLink>
          {subject ? (
            <>
              <span className="muted">{me.data?.display_name ?? subject}</span>
              <button type="button" className="button button--quiet" onClick={signOut}>
                Sign out
              </button>
            </>
          ) : null}
        </div>
      </header>
      <main id="main" className="content" tabIndex={-1}>
        <Outlet />
      </main>
    </div>
  );
}
