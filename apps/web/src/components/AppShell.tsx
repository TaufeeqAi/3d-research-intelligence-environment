import { Dialog, SheetContent, Spinner, Toaster, TooltipProvider } from "@research/ui";
import { useCallback, useEffect, useState } from "react";
import { Link, Navigate, Outlet, useLocation } from "react-router";

import { isUnauthenticated } from "../lib/api";
import { useMe } from "../lib/hooks";
import { useTheme } from "../lib/theme";
import { paths } from "../routes";
import { useSession } from "../session";
import { BrandMark } from "./shell/BrandMark";
import { CommandPalette } from "./shell/CommandPalette";
import { useShellLocation } from "./shell/location";
import { Sidebar } from "./shell/Sidebar";
import { ThemeMenu, Topbar } from "./shell/Topbar";

/** Pages that need a signed-in user; anyone else is sent to sign in and brought back. */
export function RequireSession() {
  const { subject, expire } = useSession();
  const location = useLocation();
  const me = useMe();
  const expired = subject !== null && isUnauthenticated(me.error);

  useEffect(() => {
    if (expired) expire();
  }, [expired, expire]);

  if (subject === null || expired) {
    return <Navigate to={paths.signIn(location.pathname + location.search)} replace />;
  }
  return <Outlet />;
}

/** Shown while a stored sign-in is being restored, before the first page is chosen. */
function RestoringSession() {
  return (
    <main
      id="main"
      className="flex min-h-screen items-center justify-center gap-2 text-sm text-fg-muted"
      aria-live="polite"
    >
      <Spinner />
      Restoring your session…
    </main>
  );
}

function SkipLink() {
  return (
    <a
      href="#main"
      className="sr-only z-50 rounded-md bg-surface px-3 py-2 text-sm font-medium shadow-pop focus:not-sr-only focus:fixed focus:top-3 focus:left-3"
    >
      Skip to content
    </a>
  );
}

/** Pages anyone may open (sign-in, system status) when nobody is signed in. */
function PublicShell() {
  const { pathname } = useLocation();
  if (pathname === paths.signIn().split("?")[0] || pathname === paths.authCallback()) {
    return (
      <main id="main" tabIndex={-1} className="outline-none">
        <Outlet />
      </main>
    );
  }
  return (
    <div className="min-h-screen">
      <SkipLink />
      <header className="flex h-14 items-center gap-3 border-b border-border bg-surface px-4 lg:px-6">
        <Link to={paths.home()} className="flex items-center gap-2.5 text-fg hover:no-underline">
          <BrandMark />
          <span className="text-[0.9375rem] font-semibold tracking-tight">
            Research Intelligence
          </span>
        </Link>
        <div className="ml-auto flex items-center gap-2">
          <ThemeMenu />
          <Link to={paths.signIn()} className="text-[0.8125rem] font-medium">
            Sign in
          </Link>
        </div>
      </header>
      <main id="main" tabIndex={-1} className="mx-auto w-full max-w-6xl px-4 py-8 outline-none">
        <Outlet />
      </main>
    </div>
  );
}

/** The signed-in app: sidebar, top bar with search, and the page. */
function SignedInShell() {
  const [navigationOpen, setNavigationOpen] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const closeNavigation = useCallback(() => setNavigationOpen(false), []);
  // The research map fills the page edge to edge, under the top bar.
  const immersive = useShellLocation().segment === "map";

  return (
    <div className="flex min-h-screen">
      <SkipLink />
      <aside className="sticky top-0 hidden h-screen w-64 shrink-0 border-r border-border lg:block">
        <Sidebar />
      </aside>
      <Dialog open={navigationOpen} onOpenChange={setNavigationOpen}>
        <SheetContent title="Navigation" side="left" bare className="w-72 lg:hidden">
          <Sidebar onNavigate={closeNavigation} />
        </SheetContent>
      </Dialog>
      <div className="flex min-w-0 flex-1 flex-col">
        <Topbar
          onOpenNavigation={() => setNavigationOpen(true)}
          onOpenSearch={() => setSearchOpen(true)}
        />
        <main
          id="main"
          tabIndex={-1}
          className={
            immersive
              ? "w-full min-w-0 flex-1 outline-none"
              : "mx-auto w-full max-w-[1440px] min-w-0 flex-1 px-4 py-6 outline-none sm:px-6 lg:px-8 lg:py-8"
          }
        >
          <Outlet />
        </main>
      </div>
      <CommandPalette open={searchOpen} onOpenChange={setSearchOpen} />
    </div>
  );
}

export function AppShell() {
  const { status, subject } = useSession();
  const { resolved } = useTheme();
  return (
    <TooltipProvider delayDuration={250}>
      {status === "pending" ? <RestoringSession /> : subject ? <SignedInShell /> : <PublicShell />}
      <Toaster theme={resolved} />
    </TooltipProvider>
  );
}
