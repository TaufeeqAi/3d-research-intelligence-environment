import { useParams } from "react-router";

import { PageHeader } from "../../components/PageHeader";
import { QueryState } from "../../components/QueryState";
import { useMe, useWorkspace, useWorkspaces } from "../../lib/hooks";
import { OrganizationPeople, OrganizationTokens } from "./OrganizationAccess";
import { OwnSessions, OwnTokens } from "./OwnAccess";
import type { TokenOrganization } from "./TokenDialogs";

/**
 * API tokens and sessions (ADR-035): the person's own, and for an administrator those of the
 * organization the workspace belongs to.
 */
export function AccessPage() {
  const { workspaceId = "" } = useParams();
  const me = useMe();
  const workspace = useWorkspace(workspaceId);
  const workspaces = useWorkspaces();
  return (
    <div className="grid grid-cols-1 gap-6">
      <PageHeader
        title="Access and API tokens"
        description="Give programs their own access, and end access that should stop."
      />
      <QueryState query={workspace} what="workspace">
        {({ organization_id }) => {
          const role = me.data?.roles.find((item) => item.organization_id === organization_id);
          if (!role) return null;
          const organization: TokenOrganization = {
            id: organization_id,
            name: role.organization_name,
            permissions: role.permissions,
            workspaces: (workspaces.data?.items ?? []).filter(
              (item) => item.organization_id === organization_id && item.status === "active",
            ),
          };
          return (
            <>
              <OwnTokens organization={organization} workspaceId={workspaceId} />
              <OwnSessions />
              {role.permissions.includes("manage_access") ? (
                <>
                  <OrganizationTokens organization={organization} />
                  <OrganizationPeople organization={organization} />
                </>
              ) : null}
            </>
          );
        }}
      </QueryState>
    </div>
  );
}
