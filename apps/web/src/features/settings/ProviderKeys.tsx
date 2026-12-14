import type { ModelProvider, ProviderCredential, WorkspaceAiSettings } from "@research/api-client";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  cn,
  Dialog,
  DialogClose,
  DialogContent,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  EmptyState,
  Field,
  Input,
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
import {
  ExternalLink,
  KeyRound,
  MoreHorizontal,
  Pencil,
  Plus,
  RefreshCw,
  ShieldCheck,
  Trash2,
} from "lucide-react";
import { useRef, useState, type FormEvent, type ReactNode, type RefObject } from "react";

import { ActionError, QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { formatRelative, plural } from "../../lib/format";
import { useApi } from "../../session";
import { providerName, useModelProviders, useRefreshAiSettings } from "./hooks";

/**
 * A password field whose value React never holds: it is read once when the form is sent, so the
 * key is not kept in state, in the query cache, or in the page's markup.
 */
function SecretInput({
  inputRef,
  label,
  hint,
  required,
  onPresence,
}: {
  inputRef: RefObject<HTMLInputElement | null>;
  label: string;
  hint?: ReactNode;
  required: boolean;
  onPresence: (present: boolean) => void;
}) {
  return (
    <Field label={label} hint={hint}>
      <Input
        ref={inputRef}
        type="password"
        autoComplete="off"
        spellCheck={false}
        required={required}
        placeholder="Paste the key"
        onInput={(event) => onPresence(event.currentTarget.value.trim().length > 0)}
      />
    </Field>
  );
}

function takeSecret(inputRef: RefObject<HTMLInputElement | null>): string | null {
  const value = inputRef.current?.value.trim() ?? "";
  return value || null;
}

function clearSecret(inputRef: RefObject<HTMLInputElement | null>) {
  if (inputRef.current) inputRef.current.value = "";
}

/* Adding a key ---------------------------------------------------------------------------- */

function ProviderChoice({
  providers,
  selected,
  onSelect,
}: {
  providers: readonly ModelProvider[];
  selected: string | null;
  onSelect: (provider: ModelProvider) => void;
}) {
  return (
    <div role="radiogroup" aria-label="Provider" className="grid gap-2 sm:grid-cols-2">
      {providers.map((provider) => {
        const checked = provider.id === selected;
        return (
          <button
            key={provider.id}
            type="button"
            role="radio"
            aria-checked={checked}
            onClick={() => onSelect(provider)}
            className={cn(
              "grid gap-1 rounded-lg border bg-surface p-3 text-left transition-colors",
              "hover:border-border-strong focus-visible:ring-3 focus-visible:ring-ring/40 focus-visible:outline-none",
              checked ? "border-accent ring-1 ring-accent" : "border-border",
            )}
          >
            <span className="flex items-center gap-2 text-sm font-semibold text-fg">
              {provider.name}
              {provider.free_tier ? <Badge tone="success">Free tier</Badge> : null}
            </span>
            <span className="text-xs leading-snug text-fg-muted">{provider.description}</span>
          </button>
        );
      })}
    </div>
  );
}

function AddKeyForm({
  settings,
  providers,
  onDone,
}: {
  settings: WorkspaceAiSettings;
  providers: readonly ModelProvider[];
  onDone: () => void;
}) {
  const api = useApi();
  const refresh = useRefreshAiSettings();
  const keyRef = useRef<HTMLInputElement>(null);
  const [provider, setProvider] = useState<ModelProvider | null>(null);
  const [label, setLabel] = useState("");
  const [labelEdited, setLabelEdited] = useState(false);
  const [baseUrl, setBaseUrl] = useState("");
  const [hasKey, setHasKey] = useState(false);

  const takesKey = provider ? provider.needs_key || provider.id === "openai_compatible" : false;

  const save = useMutation({
    // The key is read from the field here, never passed as the mutation's variables, so the
    // mutation cache does not keep it.
    mutationFn: () => {
      if (!provider) throw new Error("Choose a provider first.");
      return unwrap(
        api.POST("/api/v1/organizations/{organization_id}/ai/credentials", {
          params: { path: { organization_id: settings.organization_id } },
          body: {
            provider: provider.id,
            label: label.trim() || provider.name,
            api_key: takesKey ? takeSecret(keyRef) : null,
            base_url: provider.base_url_editable ? baseUrl.trim() || null : null,
          },
        }),
      );
    },
    onSuccess: async (checked) => {
      clearSecret(keyRef);
      await refresh();
      toast.success(
        `${checked.credential.label} saved · ${plural(checked.models.length, "model")} available`,
      );
      onDone();
    },
  });

  function choose(next: ModelProvider) {
    setProvider(next);
    if (!labelEdited) setLabel(next.name);
    setBaseUrl(next.base_url_editable ? (next.base_url ?? "") : "");
    save.reset();
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (provider) save.mutate();
  }

  const ready =
    provider !== null &&
    (!provider.needs_key || hasKey) &&
    (!provider.base_url_editable || baseUrl.trim().length > 0);

  return (
    <form className="grid gap-5" onSubmit={submit} aria-label="Add a provider key">
      <ProviderChoice providers={providers} selected={provider?.id ?? null} onSelect={choose} />
      {provider ? (
        <div className="grid gap-4 rounded-lg border border-border bg-surface-2/40 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="m-0 text-sm font-semibold text-fg">{provider.name}</p>
            {provider.key_url ? (
              <a
                href={provider.key_url}
                target="_blank"
                rel="noreferrer noopener"
                className="inline-flex items-center gap-1 text-[0.8125rem]"
              >
                {provider.needs_key ? "Get a key" : "Set it up"}
                <ExternalLink className="size-3.5" aria-hidden="true" />
              </a>
            ) : null}
          </div>
          <Field label="Name" hint="Tells keys apart, for example “Groq (lab account)”.">
            <Input
              required
              maxLength={80}
              value={label}
              onChange={(event) => {
                setLabel(event.target.value);
                setLabelEdited(true);
              }}
            />
          </Field>
          {takesKey ? (
            <SecretInput
              inputRef={keyRef}
              label={provider.needs_key ? "API key" : "API key (optional)"}
              required={provider.needs_key}
              onPresence={setHasKey}
              hint="Checked with the provider, then stored encrypted. It is never shown again."
            />
          ) : null}
          {provider.base_url_editable ? (
            <Field
              label="Base URL"
              hint={
                provider.id === "ollama"
                  ? "Where Ollama listens on the server's machine."
                  : "The address of the OpenAI-compatible API, ending in /v1."
              }
            >
              <Input
                required
                type="url"
                maxLength={500}
                value={baseUrl}
                placeholder="https://models.example.org/v1"
                onChange={(event) => setBaseUrl(event.target.value)}
              />
            </Field>
          ) : null}
        </div>
      ) : (
        <p className="m-0 text-[0.8125rem] text-fg-muted">Choose the provider of the key.</p>
      )}
      <ActionError error={save.error} />
      <div className="flex justify-end gap-2">
        <DialogClose asChild>
          <Button variant="secondary">Cancel</Button>
        </DialogClose>
        <Button type="submit" variant="primary" disabled={!ready || save.isPending}>
          {save.isPending ? "Checking…" : "Check and save"}
        </Button>
      </div>
    </form>
  );
}

function AddKey({ settings }: { settings: WorkspaceAiSettings }) {
  const [open, setOpen] = useState(false);
  const providers = useModelProviders();
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <Button
        variant="primary"
        size="sm"
        disabled={!settings.key_storage_ready}
        onClick={() => setOpen(true)}
      >
        <Plus />
        Add key
      </Button>
      <DialogContent
        size="lg"
        title="Add a provider key"
        description={`The key is checked with the provider before it is stored, and every workspace of ${settings.organization_name || "the organization"} can use it.`}
      >
        <QueryState query={providers} what="providers">
          {(data) => (
            <AddKeyForm settings={settings} providers={data.items} onDone={() => setOpen(false)} />
          )}
        </QueryState>
      </DialogContent>
    </Dialog>
  );
}

/* Changing a key -------------------------------------------------------------------------- */

type RowAction = "replace" | "rename" | "delete";

function ReplaceForm({
  settings,
  credential,
  onDone,
}: {
  settings: WorkspaceAiSettings;
  credential: ProviderCredential;
  onDone: () => void;
}) {
  const api = useApi();
  const refresh = useRefreshAiSettings();
  const keyRef = useRef<HTMLInputElement>(null);
  const [hasKey, setHasKey] = useState(false);
  const keyed = credential.provider !== "ollama";
  const editableUrl =
    credential.provider === "ollama" || credential.provider === "openai_compatible";
  const [baseUrl, setBaseUrl] = useState(credential.base_url ?? "");

  const save = useMutation({
    mutationFn: () =>
      unwrap(
        api.PATCH("/api/v1/organizations/{organization_id}/ai/credentials/{credential_id}", {
          params: {
            path: { organization_id: settings.organization_id, credential_id: credential.id },
          },
          body: {
            api_key: keyed ? takeSecret(keyRef) : null,
            base_url:
              editableUrl && baseUrl.trim() !== (credential.base_url ?? "") ? baseUrl.trim() : null,
          },
        }),
      ),
    onSuccess: async (checked) => {
      clearSecret(keyRef);
      await refresh();
      toast.success(
        `${checked.credential.label} updated · ${plural(checked.models.length, "model")} available`,
      );
      onDone();
    },
  });

  const changed = hasKey || (editableUrl && baseUrl.trim() !== (credential.base_url ?? ""));

  return (
    <form
      className="grid gap-4"
      aria-label={`Update ${credential.label}`}
      onSubmit={(event) => {
        event.preventDefault();
        if (changed) save.mutate();
      }}
    >
      {keyed ? (
        <SecretInput
          inputRef={keyRef}
          label="New API key"
          required={!editableUrl}
          onPresence={setHasKey}
          hint="The old key stops being used as soon as the new one is saved."
        />
      ) : null}
      {editableUrl ? (
        <Field label="Base URL">
          <Input
            type="url"
            maxLength={500}
            value={baseUrl}
            onChange={(event) => setBaseUrl(event.target.value)}
          />
        </Field>
      ) : null}
      <ActionError error={save.error} />
      <div className="flex justify-end gap-2">
        <DialogClose asChild>
          <Button variant="secondary">Cancel</Button>
        </DialogClose>
        <Button type="submit" variant="primary" disabled={!changed || save.isPending}>
          {save.isPending ? "Checking…" : "Check and save"}
        </Button>
      </div>
    </form>
  );
}

function RenameForm({
  settings,
  credential,
  onDone,
}: {
  settings: WorkspaceAiSettings;
  credential: ProviderCredential;
  onDone: () => void;
}) {
  const api = useApi();
  const refresh = useRefreshAiSettings();
  const [label, setLabel] = useState(credential.label);
  const save = useMutation({
    mutationFn: () =>
      unwrap(
        api.PATCH("/api/v1/organizations/{organization_id}/ai/credentials/{credential_id}", {
          params: {
            path: { organization_id: settings.organization_id, credential_id: credential.id },
          },
          body: { label: label.trim() },
        }),
      ),
    onSuccess: async () => {
      await refresh();
      toast.success("Key renamed");
      onDone();
    },
  });
  return (
    <form
      className="grid gap-4"
      aria-label={`Rename ${credential.label}`}
      onSubmit={(event) => {
        event.preventDefault();
        if (label.trim()) save.mutate();
      }}
    >
      <Field label="Name">
        <Input
          autoFocus
          required
          maxLength={80}
          value={label}
          onChange={(event) => setLabel(event.target.value)}
        />
      </Field>
      <ActionError error={save.error} />
      <div className="flex justify-end gap-2">
        <DialogClose asChild>
          <Button variant="secondary">Cancel</Button>
        </DialogClose>
        <Button
          type="submit"
          variant="primary"
          disabled={!label.trim() || label.trim() === credential.label || save.isPending}
        >
          Rename
        </Button>
      </div>
    </form>
  );
}

function DeleteConfirm({
  settings,
  credential,
  onDone,
}: {
  settings: WorkspaceAiSettings;
  credential: ProviderCredential;
  onDone: () => void;
}) {
  const api = useApi();
  const refresh = useRefreshAiSettings();
  const remove = useMutation({
    mutationFn: () =>
      unwrap(
        api.DELETE("/api/v1/organizations/{organization_id}/ai/credentials/{credential_id}", {
          params: {
            path: { organization_id: settings.organization_id, credential_id: credential.id },
          },
        }),
      ),
    onSuccess: async () => {
      await refresh();
      toast.success(`${credential.label} deleted`);
      onDone();
    },
  });
  return (
    <div className="grid gap-4">
      <p className="m-0 text-sm text-fg-muted">
        The key is removed from the server. A key that a task uses cannot be deleted: choose another
        model for that task first.
      </p>
      <ActionError error={remove.error} />
      <div className="flex justify-end gap-2">
        <DialogClose asChild>
          <Button variant="secondary">Cancel</Button>
        </DialogClose>
        <Button variant="danger" disabled={remove.isPending} onClick={() => remove.mutate()}>
          {remove.isPending ? "Deleting…" : "Delete key"}
        </Button>
      </div>
    </div>
  );
}

const ACTION_TITLE: Record<RowAction, (label: string) => string> = {
  replace: (label) => `Update ${label}`,
  rename: (label) => `Rename ${label}`,
  delete: (label) => `Delete “${label}”?`,
};

function KeyActions({
  settings,
  credential,
}: {
  settings: WorkspaceAiSettings;
  credential: ProviderCredential;
}) {
  const api = useApi();
  const refresh = useRefreshAiSettings();
  const [action, setAction] = useState<RowAction | null>(null);
  const check = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/organizations/{organization_id}/ai/credentials/{credential_id}/check", {
          params: {
            path: { organization_id: settings.organization_id, credential_id: credential.id },
          },
        }),
      ),
    onSuccess: async (checked) => {
      await refresh();
      if (checked.credential.check_error) {
        toast.warning(`${checked.credential.label}: ${checked.credential.check_error}`);
      } else {
        toast.success(
          `${checked.credential.label} works · ${plural(checked.models.length, "model")} available`,
        );
      }
    },
    onError: (error) => toast.error(error.message),
  });
  const close = () => setAction(null);
  const keyed = credential.provider !== "ollama";

  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="ghost" size="icon-sm" aria-label={`Actions for ${credential.label}`}>
            <MoreHorizontal />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          <DropdownMenuItem disabled={check.isPending} onSelect={() => check.mutate()}>
            <RefreshCw />
            Check now
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={() => setAction("replace")}>
            <KeyRound />
            {keyed ? "Replace key…" : "Change address…"}
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={() => setAction("rename")}>
            <Pencil />
            Rename…
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem destructive onSelect={() => setAction("delete")}>
            <Trash2 />
            Delete…
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <Dialog open={action !== null} onOpenChange={(open) => (open ? null : close())}>
        {action ? (
          <DialogContent size="sm" title={ACTION_TITLE[action](credential.label)}>
            {action === "replace" ? (
              <ReplaceForm settings={settings} credential={credential} onDone={close} />
            ) : action === "rename" ? (
              <RenameForm settings={settings} credential={credential} onDone={close} />
            ) : (
              <DeleteConfirm settings={settings} credential={credential} onDone={close} />
            )}
          </DialogContent>
        ) : null}
      </Dialog>
    </>
  );
}

/* The card -------------------------------------------------------------------------------- */

function KeyStatus({ credential }: { credential: ProviderCredential }) {
  return (
    <div className="grid gap-1">
      {credential.status === "active" ? (
        <StatusBadge tone={credential.check_error ? "warning" : "ok"}>
          {credential.check_error ? "Not reachable" : "Active"}
        </StatusBadge>
      ) : (
        <StatusBadge tone="error">Rejected</StatusBadge>
      )}
      {credential.check_error ? (
        <span className="max-w-64 text-xs text-fg-muted">{credential.check_error}</span>
      ) : null}
    </div>
  );
}

export function ProviderKeys({ settings }: { settings: WorkspaceAiSettings }) {
  const manage = settings.can_manage_organization;
  const credentials = settings.credentials;
  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>Provider keys</CardTitle>
          <CardDescription>
            Keys of {settings.organization_name || "the organization"}. Every workspace of the
            organization can use them; only the last characters of a key are ever shown.
          </CardDescription>
        </div>
        {manage ? <AddKey settings={settings} /> : null}
      </CardHeader>
      {credentials.length === 0 ? (
        <CardContent>
          <EmptyState icon={ShieldCheck} title="No provider keys yet" compact>
            {manage
              ? "Add a key from Anthropic, OpenAI, Gemini, or a free provider such as Groq or OpenRouter, then choose its models for the tasks below."
              : "An organization administrator can add keys. Until then every task uses the server's configuration."}
          </EmptyState>
        </CardContent>
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Key</TableHead>
              <TableHead>Ends in</TableHead>
              <TableHead>Status</TableHead>
              <TableHead>Last checked</TableHead>
              {manage ? (
                <TableHead>
                  <span className="sr-only">Actions</span>
                </TableHead>
              ) : null}
            </TableRow>
          </TableHeader>
          <TableBody>
            {credentials.map((credential) => (
              <TableRow key={credential.id}>
                <TableCell>
                  <div className="grid gap-0.5">
                    <span className="font-medium text-fg">{credential.label}</span>
                    <span className="text-xs text-fg-muted">
                      {providerName(credential.provider)}
                      {credential.base_url && credential.provider === "ollama"
                        ? ` · ${credential.base_url}`
                        : ""}
                      {credential.provider === "openai_compatible" && credential.base_url
                        ? ` · ${credential.base_url}`
                        : ""}
                    </span>
                  </div>
                </TableCell>
                <TableCell className="font-mono text-xs text-fg-muted">
                  {credential.key_hint ?? "No key"}
                </TableCell>
                <TableCell>
                  <KeyStatus credential={credential} />
                </TableCell>
                <TableCell className="text-[0.8125rem] whitespace-nowrap text-fg-muted">
                  {formatRelative(credential.checked_at)}
                </TableCell>
                {manage ? (
                  <TableCell className="w-12 text-right">
                    <KeyActions settings={settings} credential={credential} />
                  </TableCell>
                ) : null}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </Card>
  );
}
