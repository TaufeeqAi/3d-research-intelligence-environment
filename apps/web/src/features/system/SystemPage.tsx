import { ExplorerPreview } from "../../components/ExplorerPreview";
import { PageHeader } from "../../components/PageHeader";
import { SystemStatus } from "../../components/SystemStatus";
import { useApi } from "../../session";

/** Whether this client reaches the API and its dependencies; open without signing in. */
export function SystemPage() {
  const api = useApi();
  return (
    <div className="stack">
      <PageHeader
        title="System"
        description="The connection from this client to the research API."
      />
      <SystemStatus client={api} />
      <ExplorerPreview />
    </div>
  );
}
