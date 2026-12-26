import type { DeletionPreview } from "@research/api-client";
import {
  Button,
  Dialog,
  DialogClose,
  DialogContent,
  DialogTrigger,
  Field,
  Input,
  Notice,
  toast,
} from "@research/ui";
import { useMutation } from "@tanstack/react-query";
import { Trash2 } from "lucide-react";
import { useId, useState, type FormEvent } from "react";

import { ActionError, QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { plural } from "../../lib/format";
import { useApi } from "../../session";
import { targetWord, useDeletionPreview, useRefreshAfterDeletion, type DataTarget } from "./hooks";
import { countLines, graceText } from "./wording";

function WhatHappens({ target, preview }: { target: DataTarget; preview: DeletionPreview }) {
  const heading = useId();
  const lines = countLines(preview.removed);
  const papers = preview.kept.papers ?? 0;
  const grace = graceText(preview.grace_seconds);
  return (
    <div className="grid gap-3 text-sm text-fg-muted">
      <div>
        <h3 id={heading} className="m-0 text-sm font-semibold text-fg">
          What will be deleted
        </h3>
        <ul
          aria-labelledby={heading}
          className="m-0 mt-1.5 grid list-disc gap-x-6 gap-y-0.5 pl-5 sm:grid-cols-2"
        >
          {lines.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      </div>
      {target.projectId ? (
        <p className="m-0">
          <strong className="font-semibold text-fg">What stays:</strong>{" "}
          {papers > 0
            ? `the ${plural(papers, "paper")} of this project, with everything read from them.`
            : "the papers in the library."}{" "}
          They belong to the workspace, and other projects may use them. Exports of the whole
          workspace are deleted, because they contain this project.
        </p>
      ) : (
        <p className="m-0">
          Every project, paper and file of this workspace goes. Other workspaces are not touched.
        </p>
      )}
      <Notice tone="warning">
        {grace
          ? `You have ${grace} to change your mind. Until then the ${targetWord(target)} can be read and exported, but not changed. After that it cannot be brought back.`
          : `The deletion starts within minutes and the ${targetWord(target)} cannot be brought back.`}
      </Notice>
    </div>
  );
}

function ConfirmForm({
  target,
  preview,
  onDone,
}: {
  target: DataTarget;
  preview: DeletionPreview;
  onDone: () => void;
}) {
  const api = useApi();
  const refresh = useRefreshAfterDeletion(target.workspaceId);
  const [typed, setTyped] = useState("");
  const { workspaceId, projectId } = target;
  const word = targetWord(target);
  const request = useMutation({
    mutationFn: () => {
      const body = { confirm_name: typed };
      return projectId
        ? unwrap(
            api.POST("/api/v1/workspaces/{workspace_id}/projects/{project_id}/deletion", {
              params: { path: { workspace_id: workspaceId, project_id: projectId } },
              body,
            }),
          )
        : unwrap(
            api.POST("/api/v1/workspaces/{workspace_id}/deletion", {
              params: { path: { workspace_id: workspaceId } },
              body,
            }),
          );
    },
    onSuccess: async () => {
      toast.success(`The ${word} “${preview.name}” will be deleted`);
      onDone();
      await refresh();
    },
  });
  // The server compares the name again; this only keeps the button from inviting a mistake.
  const matches = typed.trim() === preview.name.trim();

  function submit(event: FormEvent) {
    event.preventDefault();
    if (matches && !request.isPending) request.mutate();
  }

  return (
    <form className="grid gap-4" onSubmit={submit} aria-label={`Delete ${word}`}>
      <WhatHappens target={target} preview={preview} />
      <Field
        label={`Type the name of the ${word} to confirm`}
        hint={
          <>
            Its name is <strong className="font-semibold text-fg select-all">{preview.name}</strong>
          </>
        }
      >
        <Input
          autoComplete="off"
          spellCheck={false}
          value={typed}
          onChange={(event) => setTyped(event.target.value)}
        />
      </Field>
      <ActionError error={request.error} />
      <div className="flex flex-wrap justify-end gap-2">
        <DialogClose asChild>
          <Button variant="secondary">Keep the {word}</Button>
        </DialogClose>
        <Button type="submit" variant="danger" disabled={!matches || request.isPending}>
          {request.isPending ? "Requesting…" : `Delete this ${word}`}
        </Button>
      </div>
    </form>
  );
}

/** The button and the dialog that ask for a deletion: counts first, then the typed name. */
export function DeleteDialog({ target }: { target: DataTarget }) {
  const [open, setOpen] = useState(false);
  const preview = useDeletionPreview(target, open);
  const word = targetWord(target);
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button variant="danger-outline">
          <Trash2 />
          Delete this {word}…
        </Button>
      </DialogTrigger>
      <DialogContent
        size="lg"
        title={`Delete the ${word} “${target.name}”?`}
        description="Read what goes and what stays before you confirm."
      >
        <QueryState query={preview} what="numbers">
          {(data) => <ConfirmForm target={target} preview={data} onDone={() => setOpen(false)} />}
        </QueryState>
      </DialogContent>
    </Dialog>
  );
}
