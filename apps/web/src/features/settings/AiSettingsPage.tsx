import { Notice } from "@research/ui";
import { useParams } from "react-router";

import { PageHeader } from "../../components/PageHeader";
import { QueryState } from "../../components/QueryState";
import { useAiSettings } from "./hooks";
import { ProviderKeys } from "./ProviderKeys";
import { TaskModels } from "./TaskModels";

/** Provider keys of the organization, and which model each task uses in this workspace. */
export function AiSettingsPage() {
  const { workspaceId = "" } = useParams();
  const settings = useAiSettings(workspaceId);
  return (
    <div className="grid grid-cols-1 gap-6">
      <PageHeader
        title="AI models"
        description="Choose which model does each task. Keys are stored encrypted on the server and never shown again."
      />
      <QueryState query={settings} what="AI model settings">
        {(data) => (
          <>
            {data.key_storage_ready ? null : (
              <Notice tone="warning" title="Keys cannot be stored on this server yet">
                The server has no master key for provider keys. Run{" "}
                <code>pnpm api:cli generate-credentials-key</code>, put the value in{" "}
                <code>RESEARCH_CREDENTIALS_KEY</code> in <code>.env</code>, and restart the API and
                the worker.
              </Notice>
            )}
            <ProviderKeys settings={data} />
            <TaskModels workspaceId={workspaceId} settings={data} />
          </>
        )}
      </QueryState>
    </div>
  );
}
