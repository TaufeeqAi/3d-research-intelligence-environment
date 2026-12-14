import type {
  TaskChoice,
  TaskChoiceIn,
  TaskSetting,
  WorkspaceAiSettings,
} from "@research/api-client";
import {
  Badge,
  Button,
  Card,
  CardDescription,
  CardHeader,
  CardTitle,
  Command,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
  CommandLoading,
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
import { Building2, Check, FolderCog, Info } from "lucide-react";
import { useState, type FormEvent } from "react";

import { ActionError } from "../../components/QueryState";
import { errorMessage, unwrap } from "../../lib/api";
import { formatCount } from "../../lib/format";
import { useApi } from "../../session";
import {
  choiceLabel,
  inherited,
  providerName,
  SOURCE_LABEL,
  useCredentialModels,
  useRefreshAiSettings,
  type Scope,
} from "./hooks";

const SOURCE_TONE = { workspace: "accent", organization: "info", server: "neutral" } as const;

type Kind = TaskChoiceIn["kind"];

/* Choosing a model ------------------------------------------------------------------------ */

function ModelPicker({
  organizationId,
  credentialId,
  value,
  onChange,
}: {
  organizationId: string;
  credentialId: string;
  value: string;
  onChange: (model: string) => void;
}) {
  const models = useCredentialModels(organizationId, credentialId);
  const [search, setSearch] = useState("");
  const typed = search.trim();
  const items = models.data?.items ?? [];
  const known = items.some((item) => item.id === typed);

  return (
    <div className="grid gap-1.5">
      <span className="text-[0.8125rem] font-medium text-fg">Model</span>
      <Command label="Model" className="max-h-72">
        <CommandInput
          value={search}
          onValueChange={setSearch}
          placeholder="Search the key's models, or type a model name"
          aria-label="Search models"
        />
        <CommandList className="max-h-52">
          {models.isPending ? <CommandLoading>Loading the models…</CommandLoading> : null}
          {typed && !known ? (
            <CommandItem value={`custom ${typed}`} forceMount onSelect={() => onChange(typed)}>
              Use “{typed}”
            </CommandItem>
          ) : null}
          <CommandEmpty>No model matches. Type its full name to use it anyway.</CommandEmpty>
          {items.length > 0 ? (
            <CommandGroup heading={`${formatCount(items.length)} models`}>
              {items.map((item) => (
                <CommandItem key={item.id} value={item.id} onSelect={() => onChange(item.id)}>
                  <Check
                    aria-hidden="true"
                    className={item.id === value ? "opacity-100" : "opacity-0"}
                  />
                  <span className="min-w-0 flex-1 truncate">{item.id}</span>
                  {item.free ? <Badge tone="success">Free</Badge> : null}
                </CommandItem>
              ))}
            </CommandGroup>
          ) : null}
        </CommandList>
      </Command>
      {models.isError ? (
        <p className="m-0 text-xs text-warning">
          The models could not be listed: {errorMessage(models.error)} You can still type a model
          name.
        </p>
      ) : null}
      <p className="m-0 text-xs text-fg-muted" aria-live="polite">
        {value ? (
          <>
            Chosen: <span className="font-mono text-fg">{value}</span>
          </>
        ) : (
          "No model chosen yet."
        )}
      </p>
    </div>
  );
}

function ChoiceForm({
  workspaceId,
  settings,
  task,
  scope,
  onDone,
}: {
  workspaceId: string;
  settings: WorkspaceAiSettings;
  task: TaskSetting;
  scope: Scope;
  onDone: () => void;
}) {
  const api = useApi();
  const refresh = useRefreshAiSettings();
  const current = scope === "workspace" ? task.workspace : task.organization;
  const credentials = settings.credentials;
  const [kind, setKind] = useState<Kind>(current?.kind ?? "inherit");
  const [credentialId, setCredentialId] = useState(
    current?.credential_id ?? credentials[0]?.id ?? "",
  );
  const [model, setModel] = useState(current?.model ?? "");
  const [tokens, setTokens] = useState(
    current?.max_output_tokens ? String(current.max_output_tokens) : "",
  );
  const from = inherited(scope, task, settings);

  const body = (): TaskChoiceIn =>
    kind === "model"
      ? {
          kind,
          credential_id: credentialId,
          model: model.trim(),
          max_output_tokens: tokens ? Number(tokens) : null,
        }
      : { kind };

  const save = useMutation({
    mutationFn: async () => {
      if (scope === "workspace") {
        await unwrap(
          api.PUT("/api/v1/workspaces/{workspace_id}/ai/tasks/{task}", {
            params: { path: { workspace_id: workspaceId, task: task.task } },
            body: body(),
          }),
        );
      } else {
        await unwrap(
          api.PUT("/api/v1/organizations/{organization_id}/ai/tasks/{task}", {
            params: { path: { organization_id: settings.organization_id, task: task.task } },
            body: body(),
          }),
        );
      }
    },
    onSuccess: async () => {
      await refresh();
      toast.success(`${task.name} saved`);
      onDone();
    },
  });

  const tokensValid =
    !tokens ||
    (Number.isInteger(Number(tokens)) && Number(tokens) >= 256 && Number(tokens) <= 200_000);
  const ready = kind !== "model" || (credentialId && model.trim() && tokensValid);

  function submit(event: FormEvent) {
    event.preventDefault();
    if (ready) save.mutate();
  }

  const options: { kind: Kind; label: string; hint?: string }[] = [
    {
      kind: "inherit",
      label: "Inherit",
      hint: `Uses ${from.from}: ${choiceLabel(task, from.choice, credentials)}.`,
    },
    ...task.kinds
      .filter((item) => item !== "model")
      .map((item) => ({ kind: item as Kind, label: task.builtin_name })),
  ];
  if (task.kinds.includes("model")) {
    options.push({
      kind: "model",
      label: "A model",
      hint:
        credentials.length === 0
          ? "Add a provider key first."
          : "Through one of the organization's provider keys.",
    });
  }

  return (
    <form className="grid gap-4" onSubmit={submit} aria-label={`${task.name} for this ${scope}`}>
      <fieldset className="m-0 grid gap-2 border-0 p-0">
        <legend className="mb-1 text-[0.8125rem] font-medium text-fg">Use</legend>
        {options.map((option) => {
          const disabled = option.kind === "model" && credentials.length === 0;
          return (
            <label
              key={option.kind}
              className="flex cursor-pointer items-start gap-2.5 rounded-md border border-border p-3 has-[:checked]:border-accent has-[:checked]:bg-accent-soft/40"
            >
              <input
                type="radio"
                name="task-choice"
                value={option.kind}
                checked={kind === option.kind}
                disabled={disabled}
                onChange={() => setKind(option.kind)}
                className="mt-0.5 accent-[var(--accent)]"
              />
              <span className="grid gap-0.5">
                <span className="text-sm font-medium text-fg">{option.label}</span>
                {option.hint ? <span className="text-xs text-fg-muted">{option.hint}</span> : null}
              </span>
            </label>
          );
        })}
      </fieldset>

      {kind === "model" ? (
        <div className="grid gap-4">
          <Field label="Provider key">
            <Select
              value={credentialId}
              onChange={(event) => {
                setCredentialId(event.target.value);
                setModel("");
              }}
            >
              {credentials.map((credential) => (
                <option key={credential.id} value={credential.id}>
                  {credential.label} ({providerName(credential.provider)})
                </option>
              ))}
            </Select>
          </Field>
          {credentialId ? (
            <ModelPicker
              organizationId={settings.organization_id}
              credentialId={credentialId}
              value={model}
              onChange={setModel}
            />
          ) : null}
          <Field
            label="Most output tokens (optional)"
            hint="Leave empty for the task's default. Between 256 and 200,000."
            error={tokensValid ? undefined : "Enter a whole number between 256 and 200,000."}
          >
            <Input
              type="number"
              inputMode="numeric"
              min={256}
              max={200000}
              step={1}
              value={tokens}
              onChange={(event) => setTokens(event.target.value)}
            />
          </Field>
        </div>
      ) : null}

      {task.task === "support_check" ? (
        <p className="m-0 flex items-start gap-1.5 text-xs text-fg-muted">
          <Info className="mt-px size-3.5 shrink-0" aria-hidden="true" />
          The support check must use a different model from Extraction and Answer drafting, so a
          model never grades its own work.
        </p>
      ) : null}

      <ActionError error={save.error} />
      <div className="flex justify-end gap-2">
        <DialogClose asChild>
          <Button variant="secondary">Cancel</Button>
        </DialogClose>
        <Button type="submit" variant="primary" disabled={!ready || save.isPending}>
          {save.isPending ? "Saving…" : "Save"}
        </Button>
      </div>
    </form>
  );
}

function ChooseButton({
  workspaceId,
  settings,
  task,
  scope,
}: {
  workspaceId: string;
  settings: WorkspaceAiSettings;
  task: TaskSetting;
  scope: Scope;
}) {
  const [open, setOpen] = useState(false);
  const where = scope === "workspace" ? "This workspace" : "Organization";
  const owner =
    scope === "workspace" ? "this workspace" : settings.organization_name || "the organization";
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <Button
        size="sm"
        variant="secondary"
        aria-label={`Choose ${task.name} for ${scope === "workspace" ? "this workspace" : "the organization"}`}
        onClick={() => setOpen(true)}
      >
        {scope === "workspace" ? <FolderCog /> : <Building2 />}
        {where}
      </Button>
      <DialogContent size="lg" title={`${task.name} for ${owner}`} description={task.description}>
        <ChoiceForm
          workspaceId={workspaceId}
          settings={settings}
          task={task}
          scope={scope}
          onDone={() => setOpen(false)}
        />
      </DialogContent>
    </Dialog>
  );
}

/* The card -------------------------------------------------------------------------------- */

function ScopeLine({
  label,
  choice,
  task,
  settings,
}: {
  label: string;
  choice: TaskChoice | null;
  task: TaskSetting;
  settings: WorkspaceAiSettings;
}) {
  return (
    <span>
      {label}:{" "}
      <span className="text-fg">
        {choice ? choiceLabel(task, choice, settings.credentials) : "Inherit"}
      </span>
    </span>
  );
}

export function TaskModels({
  workspaceId,
  settings,
}: {
  workspaceId: string;
  settings: WorkspaceAiSettings;
}) {
  const editable = settings.can_manage_organization || settings.can_manage_workspace;
  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>Task models</CardTitle>
          <CardDescription>
            Each task uses this workspace&apos;s choice, then the organization&apos;s, then the
            server&apos;s default. A change applies to work that starts after it.
          </CardDescription>
        </div>
      </CardHeader>
      {!editable ? (
        <div className="px-5 pt-4">
          <Notice tone="info">
            Only organization administrators and workspace managers can change these choices.
          </Notice>
        </div>
      ) : null}
      <ul className="m-0 grid list-none divide-y divide-border p-0" aria-label="Tasks">
        {settings.tasks.map((task) => (
          <li
            key={task.task}
            className="grid grid-cols-1 gap-3 px-5 py-4 lg:grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)_auto] lg:items-center"
            aria-label={task.name}
          >
            <div className="min-w-0">
              <p className="m-0 text-sm font-semibold text-fg">{task.name}</p>
              <p className="m-0 mt-0.5 text-[0.8125rem] text-fg-muted">{task.description}</p>
            </div>
            <div className="grid min-w-0 gap-1">
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                <span
                  className="min-w-0 truncate text-sm font-medium text-fg"
                  title={choiceLabel(task, task.effective, settings.credentials)}
                >
                  {choiceLabel(task, task.effective, settings.credentials)}
                </span>
                <Badge tone={SOURCE_TONE[task.source]}>{SOURCE_LABEL[task.source]}</Badge>
              </div>
              <div className="flex flex-wrap gap-x-3 gap-y-0.5 text-xs text-fg-muted">
                <ScopeLine
                  label="Organization"
                  choice={task.organization}
                  task={task}
                  settings={settings}
                />
                <ScopeLine
                  label="This workspace"
                  choice={task.workspace}
                  task={task}
                  settings={settings}
                />
              </div>
            </div>
            {editable ? (
              <div className="flex flex-wrap gap-2 lg:justify-end">
                {settings.can_manage_organization ? (
                  <ChooseButton
                    workspaceId={workspaceId}
                    settings={settings}
                    task={task}
                    scope="organization"
                  />
                ) : null}
                {settings.can_manage_workspace ? (
                  <ChooseButton
                    workspaceId={workspaceId}
                    settings={settings}
                    task={task}
                    scope="workspace"
                  />
                ) : null}
              </div>
            ) : null}
          </li>
        ))}
      </ul>
    </Card>
  );
}
