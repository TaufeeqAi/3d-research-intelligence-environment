import type { ApiToken, OrganizationMember } from "@research/api-client";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Dialog,
  DialogClose,
  DialogContent,
  EmptyState,
  Notice,
  StatusBadge,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  toast,
} from "@research/ui";
import { useMutation } from "@tanstack/react-query";
import { KeyRound } from "lucide-react";
import { useId, useState } from "react";

import { ActionError, QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { formatRelative, humanize, plural } from "../../lib/format";
import { useMe } from "../../lib/hooks";
import { useApi } from "../../session";
import { useOrganizationApiTokens, useOrganizationMembers, useRefreshAccess } from "./hooks";
import { AlsoRevokeTokens } from "./SignOutEverywhere";
import { RevokeDialogContent, type TokenOrganization } from "./TokenDialogs";
import { TokenTable } from "./TokenTable";

/* Tokens ---------------------------------------------------------------------------------- */

function useSetTokensEnabled(organization: TokenOrganization, onDone?: () => void) {
  const api = useApi();
  const refresh = useRefreshAccess();
  return useMutation({
    mutationFn: (enabled: boolean) =>
      unwrap(
        api.PUT("/api/v1/organizations/{organization_id}/api-token-settings", {
          params: { path: { organization_id: organization.id } },
          body: { enabled },
        }),
      ),
    onSuccess: async (_, enabled) => {
      await refresh();
      toast.success(
        enabled
          ? `${organization.name} allows API tokens again`
          : `API tokens of ${organization.name} are turned off`,
      );
      onDone?.();
    },
  });
}

function TokenSwitch({
  organization,
  enabled,
}: {
  organization: TokenOrganization;
  enabled: boolean;
}) {
  const [asking, setAsking] = useState(false);
  const change = useSetTokensEnabled(organization, () => setAsking(false));
  if (!enabled) {
    return (
      <div className="grid justify-items-end gap-2">
        <Button size="sm" disabled={change.isPending} onClick={() => change.mutate(true)}>
          Allow API tokens
        </Button>
        <ActionError error={change.error} />
      </div>
    );
  }
  return (
    <>
      <Button variant="danger-outline" size="sm" onClick={() => setAsking(true)}>
        Turn off API tokens…
      </Button>
      <Dialog open={asking} onOpenChange={setAsking}>
        <DialogContent size="sm" title={`Turn off API tokens of ${organization.name}?`}>
          <div className="grid gap-4">
            <p className="m-0 text-sm text-fg-muted">
              Every program that uses a token for {organization.name} is refused from now on, and
              nobody can create one. The tokens are not revoked: if you allow them again, they work
              again until they end.
            </p>
            <ActionError error={change.error} />
            <div className="flex justify-end gap-2">
              <DialogClose asChild>
                <Button variant="secondary">Cancel</Button>
              </DialogClose>
              <Button
                variant="danger"
                disabled={change.isPending}
                onClick={() => change.mutate(false)}
              >
                {change.isPending ? "Turning off…" : "Turn off API tokens"}
              </Button>
            </div>
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}

function RevokeAction({ token }: { token: ApiToken }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button
        variant="ghost"
        size="sm"
        aria-label={`Revoke ${token.name} of ${token.owner_name}`}
        onClick={() => setOpen(true)}
      >
        Revoke…
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        {open ? (
          <RevokeDialogContent token={token} asAdministrator onDone={() => setOpen(false)} />
        ) : null}
      </Dialog>
    </>
  );
}

/** Every token for the organization, whoever it acts for, and the switch for all of them. */
export function OrganizationTokens({ organization }: { organization: TokenOrganization }) {
  const heading = useId();
  const tokens = useOrganizationApiTokens(organization.id);
  const items = tokens.data?.items ?? [];
  return (
    <section aria-labelledby={heading}>
      <Card>
        <CardHeader>
          <div className="min-w-0 flex-1 basis-80">
            <CardTitle id={heading}>API tokens of {organization.name}</CardTitle>
            <CardDescription>
              Everybody’s tokens for this organization. You can stop one, or all of them.
            </CardDescription>
          </div>
          {tokens.data ? (
            <TokenSwitch organization={organization} enabled={tokens.data.enabled} />
          ) : null}
        </CardHeader>
        {tokens.data && !tokens.data.enabled ? (
          <CardContent>
            <Notice tone="warning" title="API tokens are turned off">
              No token for {organization.name} works, also the ones shown as active.
            </Notice>
          </CardContent>
        ) : null}
        {items.length > 0 ? (
          <TokenTable
            label={`API tokens of ${organization.name}`}
            tokens={items}
            showOwner
            actions={(token) => <RevokeAction token={token} />}
          />
        ) : (
          <CardContent>
            <QueryState query={tokens} what="organization’s API tokens">
              {() => (
                <EmptyState icon={KeyRound} title="Nobody has an API token" compact>
                  Tokens of the people in {organization.name} appear here.
                </EmptyState>
              )}
            </QueryState>
          </CardContent>
        )}
      </Card>
    </section>
  );
}

/* People ---------------------------------------------------------------------------------- */

function EndSessions({
  member,
  organization,
}: {
  member: OrganizationMember;
  organization: TokenOrganization;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button
        variant="ghost"
        size="sm"
        aria-label={`Sign out ${member.display_name} everywhere`}
        onClick={() => setOpen(true)}
      >
        Sign out…
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        {open ? (
          <DialogContent size="sm" title={`Sign out ${member.display_name} everywhere?`}>
            <EndSessionsConfirm
              member={member}
              organization={organization}
              onDone={() => setOpen(false)}
            />
          </DialogContent>
        ) : null}
      </Dialog>
    </>
  );
}

function EndSessionsConfirm({
  member,
  organization,
  onDone,
}: {
  member: OrganizationMember;
  organization: TokenOrganization;
  onDone: () => void;
}) {
  const api = useApi();
  const refresh = useRefreshAccess();
  const [revoke, setRevoke] = useState(false);
  const end = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/organizations/{organization_id}/members/{user_id}/sessions/end", {
          params: { path: { organization_id: organization.id, user_id: member.user_id } },
          body: { revoke_api_tokens: revoke },
        }),
      ),
    onSuccess: async (ended) => {
      await refresh();
      toast.success(
        ended.revoked_tokens > 0
          ? `${member.display_name} is signed out · ${plural(ended.revoked_tokens, "token")} revoked`
          : `${member.display_name} is signed out`,
      );
      onDone();
    },
  });
  return (
    <div className="grid gap-4">
      <p className="m-0 text-sm text-fg-muted">
        Ends every session of {member.display_name}, in every browser and on every device. The
        account stays active: to keep somebody out, disable the account at the sign-in provider or
        on the server.
      </p>
      <AlsoRevokeTokens
        label={`Also revoke their API tokens for ${organization.name}`}
        detail="Tokens for other organizations are not touched."
        checked={revoke}
        onChange={setRevoke}
      />
      <ActionError error={end.error} />
      <div className="flex justify-end gap-2">
        <DialogClose asChild>
          <Button variant="secondary">Cancel</Button>
        </DialogClose>
        <Button variant="danger" disabled={end.isPending} onClick={() => end.mutate()}>
          {end.isPending ? "Signing out…" : "Sign out everywhere"}
        </Button>
      </div>
    </div>
  );
}

export function OrganizationPeople({ organization }: { organization: TokenOrganization }) {
  const heading = useId();
  const me = useMe();
  const members = useOrganizationMembers(organization.id);
  return (
    <section aria-labelledby={heading}>
      <Card>
        <CardHeader>
          <div>
            <CardTitle id={heading}>People in {organization.name}</CardTitle>
            <CardDescription>
              Sign somebody out everywhere when their device or their account may be in other hands.
            </CardDescription>
          </div>
        </CardHeader>
        {members.data ? (
          <Table aria-labelledby={heading}>
            <TableHeader>
              <TableRow>
                <TableHead scope="col">Person</TableHead>
                <TableHead scope="col">Role</TableHead>
                <TableHead scope="col">Account</TableHead>
                <TableHead scope="col">Sessions last ended</TableHead>
                <TableHead scope="col">
                  <span className="sr-only">Actions</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {members.data.items.map((member) => {
                const own = member.user_id === me.data?.user_id;
                return (
                  <TableRow key={member.user_id}>
                    <th scope="row" className="px-3 py-2.5 pl-5 text-left font-medium text-fg">
                      {member.display_name} {own ? <Badge tone="accent">You</Badge> : null}
                    </th>
                    <TableCell className="capitalize">{humanize(member.role)}</TableCell>
                    <TableCell>
                      <StatusBadge tone={member.status === "active" ? "ok" : "pending"}>
                        {member.status === "active" ? "Active" : "Not active"}
                      </StatusBadge>
                    </TableCell>
                    <TableCell className="text-[0.8125rem] whitespace-nowrap text-fg-muted">
                      {member.sessions_valid_from
                        ? formatRelative(member.sessions_valid_from)
                        : "Never"}
                    </TableCell>
                    <TableCell className="text-right">
                      {own ? null : <EndSessions member={member} organization={organization} />}
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        ) : (
          <CardContent>
            <QueryState query={members} what="people">
              {() => null}
            </QueryState>
          </CardContent>
        )}
      </Card>
    </section>
  );
}
