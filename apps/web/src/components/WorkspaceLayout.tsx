import { Outlet } from "react-router";

/**
 * Pages of one workspace. Its sections are in the sidebar (components/shell), which reads the
 * workspace from the URL.
 */
export function WorkspaceLayout() {
  return <Outlet />;
}
