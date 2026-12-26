import { Outlet, useParams } from "react-router";

import { PendingDeletion } from "../features/data/DeletionNotice";

/**
 * Pages of one workspace. Its sections are in the sidebar (components/shell), which reads the
 * workspace from the URL. When the workspace is going to be deleted, every page says so.
 */
export function WorkspaceLayout() {
  const { workspaceId = "" } = useParams();
  return (
    <>
      <PendingDeletion workspaceId={workspaceId} className="mb-6" />
      <Outlet />
    </>
  );
}
