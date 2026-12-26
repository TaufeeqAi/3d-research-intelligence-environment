import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  EmptyState,
  Notice,
} from "@research/ui";
import { Lock } from "lucide-react";
import { useId } from "react";
import { useParams } from "react-router";

import { PageHeader } from "../../components/PageHeader";
import { QueryState } from "../../components/QueryState";
import { useCan, useWorkspace } from "../../lib/hooks";
import { useProject } from "../projects/hooks";
import { DeleteDialog } from "./DeleteDialog";
import { Exports } from "./Exports";
import { openDeletion, targetWord, useDeletions, type DataTarget } from "./hooks";

function DeleteCard({ target }: { target: DataTarget }) {
  const heading = useId();
  const deletions = useDeletions(target.workspaceId);
  const word = targetWord(target);
  const own = openDeletion(deletions.data?.items, target.projectId);
  const workspaceGoes = target.projectId ? openDeletion(deletions.data?.items) : undefined;
  return (
    <section aria-labelledby={heading}>
      <Card>
        <CardHeader>
          <div className="min-w-0 flex-1 basis-80">
            <CardTitle id={heading}>Delete</CardTitle>
            <CardDescription>
              {target.projectId
                ? "Deletes this project with its answers, conflicts, hypotheses and notes. Its papers stay in the library."
                : "Deletes this workspace with all its projects, papers and files."}
            </CardDescription>
          </div>
          {deletions.data && !own && !workspaceGoes ? <DeleteDialog target={target} /> : null}
        </CardHeader>
        <CardContent>
          <QueryState query={deletions} what="deletions">
            {() =>
              own ? (
                <p className="m-0 text-sm text-fg-muted">
                  A deletion of this {word} is under way. See the message at the top of the page.
                </p>
              ) : workspaceGoes ? (
                <p className="m-0 text-sm text-fg-muted">
                  The whole workspace is about to be deleted, and this project with it.
                </p>
              ) : (
                <Notice tone="info">
                  Create an export first if you may need the data again. A deleted {word} cannot be
                  brought back.
                </Notice>
              )
            }
          </QueryState>
        </CardContent>
      </Card>
    </section>
  );
}

function NotAllowed({ word }: { word: string }) {
  return (
    <EmptyState title="You cannot export or delete this" icon={Lock}>
      {word === "project"
        ? "A workspace owner or an organization administrator can export or delete a project."
        : "An organization administrator can export or delete a workspace."}
    </EmptyState>
  );
}

/** Export and deletion of a workspace. Its open deletion is announced above every page. */
export function WorkspaceDataPage() {
  const { workspaceId = "" } = useParams();
  const can = useCan(workspaceId);
  const workspace = useWorkspace(workspaceId);
  return (
    <div className="grid grid-cols-1 gap-6">
      <PageHeader
        title="Export and deletion"
        description="Take the data of this workspace with you, or delete it for good."
      />
      <QueryState query={workspace} what="workspace">
        {({ name }) =>
          can("export_and_delete_workspaces") ? (
            <>
              <Exports target={{ workspaceId, name }} />
              <DeleteCard target={{ workspaceId, name }} />
            </>
          ) : (
            <NotAllowed word="workspace" />
          )
        }
      </QueryState>
    </div>
  );
}

/** Export and deletion of a project, as a section of it. */
export function ProjectDataPage() {
  const { workspaceId, project } = useProject();
  const can = useCan(workspaceId);
  if (!can("export_and_delete_projects")) return <NotAllowed word="project" />;
  const target = { workspaceId, projectId: project.id, name: project.name };
  return (
    <div className="grid grid-cols-1 gap-6">
      <Exports target={target} />
      <DeleteCard target={target} />
    </div>
  );
}
