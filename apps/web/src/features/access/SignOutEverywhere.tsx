import { Button, Checkbox, Dialog, DialogClose, DialogContent } from "@research/ui";
import { useMutation } from "@tanstack/react-query";
import { useId, useState } from "react";

import { ActionError } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { useSession } from "../../session";

/** The choice to revoke tokens as well, beside ending somebody's sessions. */
export function AlsoRevokeTokens({
  label,
  detail,
  checked,
  onChange,
}: {
  label: string;
  detail: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
}) {
  const id = useId();
  return (
    <div className="flex items-start gap-2.5">
      <Checkbox
        id={id}
        aria-describedby={`${id}-detail`}
        className="mt-0.5"
        checked={checked}
        onChange={(event) => onChange(event.target.checked)}
      />
      <div className="grid gap-0.5">
        <label htmlFor={id} className="text-sm font-medium text-fg">
          {label}
        </label>
        <span id={`${id}-detail`} className="text-xs leading-snug text-fg-muted">
          {detail}
        </span>
      </div>
    </div>
  );
}

function Confirm() {
  const { api, signOut } = useSession();
  const [revoke, setRevoke] = useState(false);
  const end = useMutation({
    mutationFn: () =>
      unwrap(api.POST("/api/v1/me/sessions/end", { body: { revoke_api_tokens: revoke } })),
    // The session of this window has ended too.
    onSuccess: () => signOut(true),
  });
  return (
    <div className="grid gap-4">
      <p className="m-0 text-sm text-fg-muted">
        Every browser and every device you are signed in on is signed out now, this one too. Do this
        when you lost a device, or left yourself signed in on a computer of somebody else.
      </p>
      <AlsoRevokeTokens
        label="Also revoke my API tokens"
        detail="Programs that act for you stop working until you give them a new token."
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

/** Ends every session of the person, from the user menu or the access page. */
export function SignOutEverywhereDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {open ? (
        <DialogContent size="sm" title="Sign out everywhere?">
          <Confirm />
        </DialogContent>
      ) : null}
    </Dialog>
  );
}
