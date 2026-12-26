import type { ApiToken, NewApiToken, Permission, Workspace } from "@research/api-client";
import {
  Button,
  Checkbox,
  Dialog,
  DialogClose,
  DialogContent,
  Field,
  Input,
  Notice,
  Select,
  toast,
} from "@research/ui";
import { useMutation } from "@tanstack/react-query";
import { Check, Copy, Plus } from "lucide-react";
import { useId, useRef, useState, type FormEvent } from "react";

import { ActionError } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { useApi } from "../../session";
import { useRefreshAccess } from "./hooks";
import {
  dayAfter,
  formatDay,
  lifetimes,
  OVERLAPS,
  previousStillWorks,
  TOKEN_SCOPES,
  usualLifetime,
} from "./wording";

/* The secret, once ------------------------------------------------------------------------ */

/**
 * The only place that shows a token. It lives in the mutation of the dialog around it, which is
 * thrown away when the dialog closes, so the page keeps no copy.
 */
function OneTimeSecret({ created, onDone }: { created: NewApiToken; onDone: () => void }) {
  const field = useRef<HTMLInputElement>(null);
  const [copied, setCopied] = useState<"no" | "yes" | "failed">("no");

  async function copy() {
    try {
      await navigator.clipboard.writeText(created.secret);
      setCopied("yes");
    } catch {
      // Without clipboard access the text is selected, ready to be copied by hand.
      field.current?.focus();
      field.current?.select();
      setCopied("failed");
    }
  }

  return (
    <div className="grid gap-4">
      <Notice tone="warning" title="Copy it now">
        This is the only time the token is shown. If you lose it, rotate it to get a new one.
      </Notice>
      <div className="flex items-end gap-2">
        <Field label="API token" className="min-w-0 flex-1">
          <Input
            ref={field}
            readOnly
            value={created.secret}
            spellCheck={false}
            className="font-mono text-xs"
            onFocus={(event) => event.currentTarget.select()}
          />
        </Field>
        <Button autoFocus variant="primary" onClick={() => void copy()}>
          {copied === "yes" ? <Check /> : <Copy />}
          Copy
        </Button>
      </div>
      <p role="status" className="m-0 min-h-5 text-[0.8125rem] text-fg-muted">
        {copied === "yes"
          ? "Copied."
          : copied === "failed"
            ? "The clipboard is not available here. The token is selected: press Ctrl+C or ⌘C."
            : ""}
      </p>
      <p className="m-0 text-[0.8125rem] text-fg-muted">
        Keep it where the program keeps its other secrets, not in its source code. The program sends
        it with every request, in the header <code>Authorization: Bearer …</code>. The token ends on{" "}
        {formatDay(created.token.expires_at)}.
      </p>
      <div className="flex justify-end">
        <Button variant="secondary" onClick={onDone}>
          Done
        </Button>
      </div>
    </div>
  );
}

/** Keeps a click beside the dialog from closing it while it shows a secret for the only time. */
function keepOpen(event: Event) {
  event.preventDefault();
}

function ExpiryField({
  days,
  maxDays,
  onChange,
}: {
  days: number;
  maxDays: number;
  onChange: (days: number) => void;
}) {
  return (
    <Field label="Expires after" hint={`Ends on ${dayAfter(days)}. A token always has an end.`}>
      <Select value={days} onChange={(event) => onChange(Number(event.target.value))}>
        {lifetimes(maxDays).map((choice) => (
          <option key={choice} value={choice}>
            {choice} days
          </option>
        ))}
      </Select>
    </Field>
  );
}

/* Creating -------------------------------------------------------------------------------- */

export interface TokenOrganization {
  id: string;
  name: string;
  /** What the person's role allows there: a token can only be given a part of it. */
  permissions: readonly Permission[];
  workspaces: readonly Workspace[];
}

const EVERY_WORKSPACE = "";

function ScopeChoice({
  permissions,
  chosen,
  onChange,
}: {
  permissions: readonly Permission[];
  chosen: ReadonlySet<Permission>;
  onChange: (chosen: ReadonlySet<Permission>) => void;
}) {
  const id = useId();
  const offered = TOKEN_SCOPES.filter((scope) => permissions.includes(scope.permission));
  return (
    <fieldset className="m-0 grid gap-2 border-0 p-0">
      <legend className="mb-1.5 p-0 text-[0.8125rem] font-medium text-fg">
        What the program may do
      </legend>
      {offered.map(({ permission, label, detail }) => (
        <div key={permission} className="flex items-start gap-2.5">
          <Checkbox
            id={`${id}-${permission}`}
            aria-describedby={`${id}-${permission}-detail`}
            className="mt-0.5"
            checked={chosen.has(permission)}
            onChange={(event) => {
              const next = new Set(chosen);
              if (event.target.checked) next.add(permission);
              else next.delete(permission);
              onChange(next);
            }}
          />
          <div className="grid gap-0.5">
            <label htmlFor={`${id}-${permission}`} className="text-sm font-medium text-fg">
              {label}
            </label>
            <span id={`${id}-${permission}-detail`} className="text-xs leading-snug text-fg-muted">
              {detail}
            </span>
          </div>
        </div>
      ))}
    </fieldset>
  );
}

function CreateDialogContent({
  organization,
  workspaceId,
  maxDays,
  onDone,
}: {
  organization: TokenOrganization;
  workspaceId: string;
  maxDays: number;
  onDone: () => void;
}) {
  const api = useApi();
  const refresh = useRefreshAccess();
  const [name, setName] = useState("");
  const [scopes, setScopes] = useState<ReadonlySet<Permission>>(new Set<Permission>(["read"]));
  const [workspace, setWorkspace] = useState(workspaceId);
  const [days, setDays] = useState(usualLifetime(maxDays));

  const create = useMutation({
    // The answer holds the secret: it goes as soon as the dialog does.
    gcTime: 0,
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/api-tokens", {
          body: {
            organization_id: organization.id,
            workspace_id: workspace === EVERY_WORKSPACE ? null : workspace,
            name: name.trim(),
            scopes: [...scopes],
            expires_in_days: days,
          },
        }),
      ),
    onSuccess: () => refresh(),
  });

  if (create.data) {
    return (
      <DialogContent title={`“${create.data.token.name}” is ready`} onInteractOutside={keepOpen}>
        <OneTimeSecret created={create.data} onDone={onDone} />
      </DialogContent>
    );
  }

  const ready = name.trim().length > 0 && scopes.size > 0;
  function submit(event: FormEvent) {
    event.preventDefault();
    if (ready && !create.isPending) create.mutate();
  }

  return (
    <DialogContent
      title="New API token"
      description="A program that has the token acts for you. It can never do more than your own role allows."
    >
      <form className="grid gap-5" onSubmit={submit} aria-label="New API token">
        <Field label="Name" hint="The program or the computer that will use it.">
          <Input
            autoFocus
            required
            maxLength={80}
            autoComplete="off"
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
        </Field>
        <ScopeChoice permissions={organization.permissions} chosen={scopes} onChange={setScopes} />
        <div className="grid items-start gap-4 sm:grid-cols-2">
          <Field label="Where" hint="Choose one workspace unless the program needs more.">
            <Select value={workspace} onChange={(event) => setWorkspace(event.target.value)}>
              {organization.workspaces.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
              <option value={EVERY_WORKSPACE}>Every workspace of {organization.name}</option>
            </Select>
          </Field>
          <ExpiryField days={days} maxDays={maxDays} onChange={setDays} />
        </div>
        <ActionError error={create.error} />
        <div className="flex justify-end gap-2">
          <DialogClose asChild>
            <Button variant="secondary">Cancel</Button>
          </DialogClose>
          <Button type="submit" variant="primary" disabled={!ready || create.isPending}>
            {create.isPending ? "Creating…" : "Create token"}
          </Button>
        </div>
      </form>
    </DialogContent>
  );
}

export function CreateToken({
  organization,
  workspaceId,
  maxDays,
}: {
  organization: TokenOrganization;
  workspaceId: string;
  maxDays: number;
}) {
  const [open, setOpen] = useState(false);
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <Button variant="primary" size="sm" onClick={() => setOpen(true)}>
        <Plus />
        New token
      </Button>
      {open ? (
        <CreateDialogContent
          organization={organization}
          workspaceId={workspaceId}
          maxDays={maxDays}
          onDone={() => setOpen(false)}
        />
      ) : null}
    </Dialog>
  );
}

/* Rotating and revoking ------------------------------------------------------------------- */

export function RotateDialogContent({
  token,
  maxDays,
  onDone,
}: {
  token: ApiToken;
  maxDays: number;
  onDone: () => void;
}) {
  const api = useApi();
  const refresh = useRefreshAccess();
  const [overlap, setOverlap] = useState(24);
  const [days, setDays] = useState(usualLifetime(maxDays));
  const rotate = useMutation({
    gcTime: 0,
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/api-tokens/{token_id}/rotate", {
          params: { path: { token_id: token.id } },
          body: { overlap_hours: overlap, expires_in_days: days },
        }),
      ),
    onSuccess: () => refresh(),
  });

  if (rotate.data) {
    return (
      <DialogContent title={`“${token.name}” has a new secret`} onInteractOutside={keepOpen}>
        <OneTimeSecret created={rotate.data} onDone={onDone} />
      </DialogContent>
    );
  }

  return (
    <DialogContent
      title={`Rotate “${token.name}”`}
      description="Makes a new token with the same name and permissions, and stops the old one."
    >
      <form
        className="grid gap-4"
        aria-label={`Rotate ${token.name}`}
        onSubmit={(event) => {
          event.preventDefault();
          if (!rotate.isPending) rotate.mutate();
        }}
      >
        <Field
          label="The old token"
          hint="Leave time to change the program. If somebody else may have the token, stop it at once."
        >
          <Select value={overlap} onChange={(event) => setOverlap(Number(event.target.value))}>
            {OVERLAPS.map(({ hours, label }) => (
              <option key={hours} value={hours}>
                {label}
              </option>
            ))}
          </Select>
        </Field>
        <ExpiryField days={days} maxDays={maxDays} onChange={setDays} />
        {previousStillWorks(token) ? (
          <Notice tone="info">
            This token was rotated a short time ago. The one from before that stops at once.
          </Notice>
        ) : null}
        <ActionError error={rotate.error} />
        <div className="flex justify-end gap-2">
          <DialogClose asChild>
            <Button variant="secondary">Cancel</Button>
          </DialogClose>
          <Button type="submit" variant="primary" disabled={rotate.isPending}>
            {rotate.isPending ? "Rotating…" : "Rotate token"}
          </Button>
        </div>
      </form>
    </DialogContent>
  );
}

/** Revokes one's own token, or as an administrator anybody's token for the organization. */
export function RevokeDialogContent({
  token,
  asAdministrator = false,
  onDone,
}: {
  token: ApiToken;
  asAdministrator?: boolean;
  onDone: () => void;
}) {
  const api = useApi();
  const refresh = useRefreshAccess();
  const revoke = useMutation({
    mutationFn: () =>
      asAdministrator
        ? unwrap(
            api.DELETE("/api/v1/organizations/{organization_id}/api-tokens/{token_id}", {
              params: { path: { organization_id: token.organization_id, token_id: token.id } },
            }),
          )
        : unwrap(
            api.DELETE("/api/v1/api-tokens/{token_id}", {
              params: { path: { token_id: token.id } },
            }),
          ),
    onSuccess: async () => {
      await refresh();
      toast.success(`“${token.name}” revoked`);
      onDone();
    },
  });
  return (
    <DialogContent size="sm" title={`Revoke “${token.name}”?`}>
      <div className="grid gap-4">
        <p className="m-0 text-sm text-fg-muted">
          {asAdministrator ? `The token acts for ${token.owner_name}. ` : ""}
          Every program that uses it is refused from now on. This cannot be undone; a program that
          still needs access gets a new token.
        </p>
        <ActionError error={revoke.error} />
        <div className="flex justify-end gap-2">
          <DialogClose asChild>
            <Button variant="secondary">Cancel</Button>
          </DialogClose>
          <Button variant="danger" disabled={revoke.isPending} onClick={() => revoke.mutate()}>
            {revoke.isPending ? "Revoking…" : "Revoke token"}
          </Button>
        </div>
      </div>
    </DialogContent>
  );
}
