import type { ApiToken } from "@research/api-client";
import {
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Dialog,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  EmptyState,
} from "@research/ui";
import { Ban, KeyRound, LogOut, MoreHorizontal, RefreshCw } from "lucide-react";
import { useId, useState } from "react";

import { QueryState } from "../../components/QueryState";
import { useApiTokens } from "./hooks";
import { SignOutEverywhereDialog } from "./SignOutEverywhere";
import {
  CreateToken,
  RevokeDialogContent,
  RotateDialogContent,
  type TokenOrganization,
} from "./TokenDialogs";
import { TokenTable } from "./TokenTable";

function TokenActions({ token, maxDays }: { token: ApiToken; maxDays: number }) {
  const [action, setAction] = useState<"rotate" | "revoke" | null>(null);
  const close = () => setAction(null);
  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="ghost" size="icon-sm" aria-label={`Actions for ${token.name}`}>
            <MoreHorizontal />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          <DropdownMenuItem onSelect={() => setAction("rotate")}>
            <RefreshCw />
            Rotate…
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem destructive onSelect={() => setAction("revoke")}>
            <Ban />
            Revoke…
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <Dialog open={action !== null} onOpenChange={(open) => (open ? null : close())}>
        {action === "rotate" ? (
          <RotateDialogContent token={token} maxDays={maxDays} onDone={close} />
        ) : action === "revoke" ? (
          <RevokeDialogContent token={token} onDone={close} />
        ) : null}
      </Dialog>
    </>
  );
}

/** The person's own tokens, in every organization. */
export function OwnTokens({
  organization,
  workspaceId,
}: {
  organization: TokenOrganization;
  workspaceId: string;
}) {
  const heading = useId();
  const tokens = useApiTokens();
  return (
    <section aria-labelledby={heading}>
      <Card>
        <CardHeader>
          <div className="min-w-0 flex-1 basis-80">
            <CardTitle id={heading}>Your API tokens</CardTitle>
            <CardDescription>
              A token lets a script or another program use the API for you, without your password.
              It has its own permissions and an end, and you can stop it at any time.
            </CardDescription>
          </div>
          {tokens.data ? (
            <CreateToken
              organization={organization}
              workspaceId={workspaceId}
              maxDays={tokens.data.max_days}
            />
          ) : null}
        </CardHeader>
        {tokens.data && tokens.data.items.length > 0 ? (
          <TokenTable
            label="Your API tokens"
            tokens={tokens.data.items}
            actions={(token) => <TokenActions token={token} maxDays={tokens.data.max_days} />}
          />
        ) : (
          <CardContent>
            <QueryState query={tokens} what="API tokens">
              {() => (
                <EmptyState icon={KeyRound} title="No API tokens" compact>
                  Create one when a program needs access. You do not need a token to use this app.
                </EmptyState>
              )}
            </QueryState>
          </CardContent>
        )}
      </Card>
    </section>
  );
}

export function OwnSessions() {
  const heading = useId();
  const [open, setOpen] = useState(false);
  return (
    <section aria-labelledby={heading}>
      <Card>
        <CardHeader>
          <div className="min-w-0 flex-1 basis-80">
            <CardTitle id={heading}>Your sessions</CardTitle>
            <CardDescription>
              Signs you out of every browser and every device at once, for example after you lost
              one.
            </CardDescription>
          </div>
          <Button variant="danger-outline" onClick={() => setOpen(true)}>
            <LogOut />
            Sign out everywhere…
          </Button>
        </CardHeader>
      </Card>
      <SignOutEverywhereDialog open={open} onOpenChange={setOpen} />
    </section>
  );
}
