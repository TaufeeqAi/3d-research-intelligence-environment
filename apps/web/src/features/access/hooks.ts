import { useQuery, useQueryClient } from "@tanstack/react-query";

import { unwrap } from "../../lib/api";
import { useApi } from "../../session";

/** The person's own API tokens in every organization, and how long a token may live here. */
export function useApiTokens() {
  const api = useApi();
  return useQuery({
    queryKey: ["api-tokens"],
    queryFn: () => unwrap(api.GET("/api/v1/api-tokens")),
  });
}

/** Every token for an organization, and whether it allows tokens. For its administrators. */
export function useOrganizationApiTokens(organizationId: string) {
  const api = useApi();
  return useQuery({
    queryKey: ["o", organizationId, "api-tokens"],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/organizations/{organization_id}/api-tokens", {
          params: { path: { organization_id: organizationId } },
        }),
      ),
  });
}

/** Who has a role in an organization. For its administrators. */
export function useOrganizationMembers(organizationId: string) {
  const api = useApi();
  return useQuery({
    queryKey: ["o", organizationId, "members"],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/organizations/{organization_id}/members", {
          params: { path: { organization_id: organizationId } },
        }),
      ),
  });
}

/** After a change: one's own token is in two lists, and ending sessions can end tokens. */
export function useRefreshAccess(): () => Promise<void> {
  const queryClient = useQueryClient();
  return async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["api-tokens"] }),
      queryClient.invalidateQueries({ queryKey: ["o"] }),
    ]);
  };
}
