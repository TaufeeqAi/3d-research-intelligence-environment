import type { Hypothesis, HypothesisStatus } from "@research/api-client";
import {
  Badge,
  Button,
  Card,
  cn,
  EmptyState,
  Field,
  Spinner,
  StatusBadge,
  Textarea,
  toast,
} from "@research/ui";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Bot, FunnelX, Lightbulb, PenLine } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";

import { ActionError, QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { formatDate, plural } from "../../lib/format";
import { useCan } from "../../lib/hooks";
import { paths } from "../../routes";
import { useApi } from "../../session";
import { useProject } from "../projects/hooks";
import { keys, useHypotheses } from "./hooks";
import { HYPOTHESIS_STATUS, HYPOTHESIS_STATUSES } from "./labels";
import { Disclosure, IconTile, Meta, SectionHeader } from "./parts";

/** "System draft" for what the system wrote and no person has decided on yet (E4). */
export function OriginTag({ hypothesis }: { hypothesis: Hypothesis }) {
  if (hypothesis.origin !== "system_generated") return null;
  const waiting = hypothesis.status === "draft" || hypothesis.status === "proposed";
  return (
    <Badge tone={waiting ? "warning" : "outline"} className="whitespace-normal">
      <Bot aria-hidden="true" />
      {waiting ? "System draft: waiting for a person" : "Drafted by the system"}
    </Badge>
  );
}

function CreateForm({ workspaceId, projectId }: { workspaceId: string; projectId: string }) {
  const api = useApi();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [statement, setStatement] = useState("");
  const [nullHypothesis, setNullHypothesis] = useState("");
  const [prediction, setPrediction] = useState("");
  const create = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/workspaces/{workspace_id}/projects/{project_id}/hypotheses", {
          params: { path: { workspace_id: workspaceId, project_id: projectId } },
          body: {
            statement: statement.trim(),
            null_hypothesis: nullHypothesis.trim() || null,
            predicted_observation: prediction.trim() || null,
            assumptions: [],
            feasibility: {},
          },
        }),
      ),
    onSuccess: (hypothesis) => {
      void queryClient.invalidateQueries({ queryKey: keys.hypotheses(workspaceId, projectId) });
      toast.success("Draft created");
      void navigate(paths.hypothesis(workspaceId, projectId, hypothesis.id));
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    create.mutate();
  }

  return (
    <Disclosure summary="Write a hypothesis" icon={PenLine}>
      <form className="grid gap-4" onSubmit={submit}>
        <Field id="new-statement" label="Statement">
          <Textarea
            rows={2}
            required
            value={statement}
            onChange={(event) => setStatement(event.target.value)}
          />
        </Field>
        <div className="grid gap-4 lg:grid-cols-2">
          <Field id="new-null" label="Null hypothesis (optional)">
            <Textarea
              rows={2}
              value={nullHypothesis}
              onChange={(event) => setNullHypothesis(event.target.value)}
            />
          </Field>
          <Field id="new-prediction" label="Predicted observation (optional)">
            <Textarea
              rows={2}
              value={prediction}
              onChange={(event) => setPrediction(event.target.value)}
            />
          </Field>
        </div>
        <p className="m-0 text-xs text-fg-subtle">
          It starts as a draft. Before review it needs falsification criteria, a record of what was
          searched and a search for counter-evidence.
        </p>
        <div className="flex flex-wrap items-center gap-2">
          <Button type="submit" variant="primary" disabled={!statement.trim() || create.isPending}>
            {create.isPending ? <Spinner className="text-current" /> : <PenLine />}
            Create the draft
          </Button>
        </div>
        <ActionError error={create.error} />
      </form>
    </Disclosure>
  );
}

function chipClass(pressed: boolean): string {
  return cn(
    "inline-flex h-7 cursor-pointer items-center rounded-full border px-3 text-xs font-medium whitespace-nowrap transition-colors",
    "focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none",
    pressed
      ? "border-accent bg-accent-soft text-accent-soft-fg"
      : "border-border bg-surface text-fg-muted hover:border-border-strong hover:text-fg",
  );
}

/** The hypotheses of the project, by status; new ones are written here or drafted elsewhere. */
export function HypothesesPage() {
  const { workspaceId, project } = useProject();
  const can = useCan(workspaceId);
  const [params, setParams] = useSearchParams();
  const requested = params.get("status");
  const status = HYPOTHESIS_STATUSES.includes(requested as HypothesisStatus)
    ? (requested as HypothesisStatus)
    : null;
  const hypotheses = useHypotheses(workspaceId, project.id, status);

  function choose(next: HypothesisStatus | null) {
    const search = new URLSearchParams(params);
    if (next) search.set("status", next);
    else search.delete("status");
    setParams(search, { replace: true });
  }

  return (
    <section aria-labelledby="hypotheses-heading" className="grid gap-6">
      <SectionHeader
        id="hypotheses-heading"
        title="Hypotheses"
        description="Every hypothesis states what would refute it, what was searched and what speaks against it. Drafts from gaps and conflicts are written by the system and wait for a person; only a reviewer accepts one."
      />
      {can("write_claims") ? <CreateForm workspaceId={workspaceId} projectId={project.id} /> : null}
      <Card>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-3 border-b border-border px-5 py-3">
          <div
            className="flex flex-wrap items-center gap-1.5"
            role="group"
            aria-label="Filter by status"
          >
            <button
              type="button"
              className={chipClass(status === null)}
              aria-pressed={status === null}
              onClick={() => choose(null)}
            >
              All
            </button>
            {HYPOTHESIS_STATUSES.map((option) => (
              <button
                key={option}
                type="button"
                className={chipClass(status === option)}
                aria-pressed={status === option}
                onClick={() => choose(option)}
              >
                {HYPOTHESIS_STATUS[option].label}
              </button>
            ))}
          </div>
          {hypotheses.data ? (
            <span className="ml-auto text-xs text-fg-subtle">
              {plural(hypotheses.data.items.length, "hypothesis", "hypotheses")}
              {hypotheses.isFetching ? " · updating…" : ""}
            </span>
          ) : null}
        </div>
        <div
          className={hypotheses.data && hypotheses.data.items.length > 0 ? undefined : "px-5 py-4"}
        >
          <QueryState query={hypotheses} what="hypotheses">
            {({ items }) =>
              items.length === 0 ? (
                <EmptyState
                  title="No hypotheses here"
                  icon={Lightbulb}
                  compact
                  action={
                    status ? (
                      <Button size="sm" onClick={() => choose(null)}>
                        <FunnelX />
                        Show every status
                      </Button>
                    ) : null
                  }
                >
                  {status
                    ? "None has this status."
                    : "Write one, or draft one from a gap or a conflict assessment."}
                </EmptyState>
              ) : (
                <ul className="m-0 list-none divide-y divide-border p-0">
                  {items.map((hypothesis) => {
                    const shown = HYPOTHESIS_STATUS[hypothesis.status];
                    return (
                      <li
                        key={hypothesis.id}
                        className="flex items-start gap-3 px-5 py-3.5 hover:bg-surface-2/50"
                      >
                        <IconTile
                          icon={Lightbulb}
                          tone={hypothesis.origin === "system_generated" ? "warning" : "accent"}
                        />
                        <div className="min-w-0 flex-1">
                          <Link
                            to={paths.hypothesis(workspaceId, project.id, hypothesis.id)}
                            className="line-clamp-2 font-medium break-words text-fg hover:text-accent hover:no-underline"
                          >
                            {hypothesis.statement}
                          </Link>
                          <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1">
                            <StatusBadge tone={shown.tone}>{shown.label}</StatusBadge>
                            <OriginTag hypothesis={hypothesis} />
                            <Meta>{formatDate(hypothesis.created_at)}</Meta>
                          </div>
                        </div>
                        <ArrowRight
                          aria-hidden="true"
                          className="mt-2 hidden size-4 shrink-0 text-fg-subtle sm:block"
                        />
                      </li>
                    );
                  })}
                </ul>
              )
            }
          </QueryState>
        </div>
      </Card>
    </section>
  );
}
