import { EmptyState } from "@research/ui";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";

import { RetractionTag } from "../../components/Badges";
import { PageHeader } from "../../components/PageHeader";
import { QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { formatDate, identifierText } from "../../lib/format";
import { useCan } from "../../lib/hooks";
import { paths } from "../../routes";
import { useApi } from "../../session";
import { UploadPanel } from "./UploadPanel";

const PAGE = 50;

export function LibraryPage() {
  const { workspaceId = "" } = useParams();
  const api = useApi();
  const can = useCan(workspaceId);
  const [offset, setOffset] = useState(0);
  const papers = useQuery({
    queryKey: ["w", workspaceId, "papers", offset],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/papers", {
          params: { path: { workspace_id: workspaceId }, query: { limit: PAGE, offset } },
        }),
      ),
  });

  return (
    <div className="stack">
      <PageHeader
        title="Library"
        description="Every paper uploaded to this workspace. Select papers into a project to search and ask questions about them."
      />
      {can("write_library") ? <UploadPanel workspaceId={workspaceId} /> : null}
      <section aria-labelledby="papers-heading" className="section">
        <h2 id="papers-heading">Papers</h2>
        <QueryState query={papers} what="papers">
          {({ items }) =>
            items.length === 0 && offset === 0 ? (
              <EmptyState title="No papers yet">
                Upload a PDF above. It is read, its claims and results are extracted and checked
                against the text, and it becomes searchable.
              </EmptyState>
            ) : (
              <>
                <div className="table-wrap">
                  <table className="table">
                    <thead>
                      <tr>
                        <th scope="col">Title</th>
                        <th scope="col">Identifiers</th>
                        <th scope="col">Added</th>
                      </tr>
                    </thead>
                    <tbody>
                      {items.map((paper) => (
                        <tr key={paper.id}>
                          <td>
                            <Link to={paths.paper(workspaceId, paper.id)}>{paper.title}</Link>
                            <RetractionTag status={paper.retraction_status} />
                          </td>
                          <td className="muted">{identifierText(paper) || "—"}</td>
                          <td className="muted nowrap">{formatDate(paper.created_at)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <div className="pager">
                  <button
                    type="button"
                    disabled={offset === 0}
                    onClick={() => setOffset(Math.max(0, offset - PAGE))}
                  >
                    Previous
                  </button>
                  <button
                    type="button"
                    disabled={items.length < PAGE}
                    onClick={() => setOffset(offset + PAGE)}
                  >
                    Next
                  </button>
                </div>
              </>
            )
          }
        </QueryState>
      </section>
    </div>
  );
}
