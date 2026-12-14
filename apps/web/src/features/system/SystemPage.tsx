import { ExplorerPreview } from "../../components/ExplorerPreview";
import { PageHeader } from "../../components/PageHeader";
import { SystemStatus } from "../../components/SystemStatus";
import { useApi } from "../../session";

/** Whether this client reaches the API and its dependencies; open without signing in. */
export function SystemPage() {
  const api = useApi();
  return (
    <div className="grid gap-6">
      <PageHeader
        title="System"
        description="The connection from this client to the research API, and the services it depends on."
      />
      <SystemStatus client={api} />
      <ExplorerPreview />
    </div>
  );
}
