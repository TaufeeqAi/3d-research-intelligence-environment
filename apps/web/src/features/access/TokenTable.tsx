import type { ApiToken } from "@research/api-client";
import {
  Badge,
  StatusBadge,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@research/ui";
import type { ReactNode } from "react";

import { useMe, useWorkspaces } from "../../lib/hooks";
import { formatDate, formatRelative } from "../../lib/format";
import { formatDay, previousStillWorks, scopeLabels, TOKEN_STATE } from "./wording";

/** Where a token works, by name. A workspace that is gone has none any more. */
function useWhere(): (token: ApiToken) => { workspace: string; organization: string } {
  const me = useMe();
  const workspaces = useWorkspaces();
  return (token) => ({
    workspace: token.workspace_id
      ? (workspaces.data?.items.find((item) => item.id === token.workspace_id)?.name ??
        "A workspace that is not open to you")
      : "Every workspace",
    organization:
      me.data?.roles.find((role) => role.organization_id === token.organization_id)
        ?.organization_name ?? "",
  });
}

function When({ token }: { token: ApiToken }) {
  if (token.state === "revoked") return <>Revoked {formatRelative(token.revoked_at)}</>;
  const day = formatDay(token.expires_at);
  return <>{token.state === "expired" ? `Ended on ${day}` : `Until ${day}`}</>;
}

/** A list of tokens. What a token really is, its secret, is not in here and cannot be shown. */
export function TokenTable({
  label,
  tokens,
  showOwner = false,
  actions,
}: {
  label: string;
  tokens: readonly ApiToken[];
  showOwner?: boolean;
  actions: (token: ApiToken) => ReactNode;
}) {
  const where = useWhere();
  return (
    <Table aria-label={label}>
      <TableHeader>
        <TableRow>
          <TableHead scope="col">Token</TableHead>
          {showOwner ? <TableHead scope="col">Acts for</TableHead> : null}
          <TableHead scope="col">May</TableHead>
          <TableHead scope="col">Where</TableHead>
          <TableHead scope="col">State</TableHead>
          <TableHead scope="col">Last used</TableHead>
          <TableHead scope="col">
            <span className="sr-only">Actions</span>
          </TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {tokens.map((token) => {
          const place = where(token);
          return (
            <TableRow key={token.id}>
              <th scope="row" className="px-3 py-2.5 pl-5 text-left align-middle font-normal">
                <span className="grid gap-0.5">
                  <span className="font-medium text-fg">{token.name}</span>
                  <span className="font-mono text-xs whitespace-nowrap text-fg-muted">
                    {token.shown_as}…
                  </span>
                </span>
              </th>
              {showOwner ? (
                <TableCell className="whitespace-nowrap">{token.owner_name}</TableCell>
              ) : null}
              <TableCell>
                <span className="flex max-w-56 flex-wrap gap-1">
                  {scopeLabels(token).map((scope) => (
                    <Badge key={scope}>{scope}</Badge>
                  ))}
                </span>
              </TableCell>
              <TableCell>
                <span className="grid gap-0.5">
                  <span className="text-fg">{place.workspace}</span>
                  <span className="text-xs text-fg-muted">{place.organization}</span>
                </span>
              </TableCell>
              <TableCell>
                <span className="grid justify-items-start gap-1">
                  <StatusBadge tone={TOKEN_STATE[token.state].tone}>
                    {TOKEN_STATE[token.state].label}
                  </StatusBadge>
                  <span className="text-xs whitespace-nowrap text-fg-muted">
                    <When token={token} />
                  </span>
                  {previousStillWorks(token) ? (
                    <span className="max-w-48 text-xs text-warning">
                      The old token works until {formatDate(token.previous_valid_until)}
                    </span>
                  ) : null}
                </span>
              </TableCell>
              <TableCell className="text-[0.8125rem] whitespace-nowrap text-fg-muted">
                {token.last_used_at ? formatRelative(token.last_used_at) : "Never"}
              </TableCell>
              <TableCell className="w-12 text-right">
                {token.state === "active" ? actions(token) : null}
              </TableCell>
            </TableRow>
          );
        })}
      </TableBody>
    </Table>
  );
}
