import type { Paper } from "@research/api-client";
import { Badge, Button, DataTable, EmptyState, Panel, Spinner, type Column } from "@research/ui";
import { useQuery } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, FileText } from "lucide-react";
import { useState } from "react";
import { Link, useParams } from "react-router";

import { PageHeader } from "../../components/PageHeader";
import { QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { formatDate, formatRelative, identifierText } from "../../lib/format";
import { useCan } from "../../lib/hooks";
import { paths } from "../../routes";
import { useApi } from "../../session";
import { UploadPanel } from "./UploadPanel";

const PAGE = 50;

const RETRACTION: Partial<Record<Paper["retraction_status"], string>> = {
  retracted: "Retracted",
  expression_of_concern: "Expression of concern",
  corrected: "Corrected",
};

function paperColumns(workspaceId: string): Column<Paper>[] {
  return [
    {
      id: "title",
      header: "Title",
      rowHeader: true,
      sortValue: (paper) => paper.title,
      className: "min-w-[18rem] max-w-[36rem]",
      cell: (paper) => {
        const retraction = RETRACTION[paper.retraction_status];
        return (
          <div className="flex items-start gap-3">
            <span
              aria-hidden="true"
              className="mt-0.5 inline-flex size-7 shrink-0 items-center justify-center rounded-md bg-surface-2 text-fg-subtle"
            >
              <FileText className="size-3.5" />
            </span>
            <div className="min-w-0">
              <Link
                to={paths.paper(workspaceId, paper.id)}
                className="font-medium text-fg hover:text-accent"
              >
                {paper.title}
              </Link>
              {retraction ? (
                <Badge tone="warning" className="ml-2 align-middle">
                  {retraction}
                </Badge>
              ) : null}
              {paper.venue ? (
                <p className="m-0 truncate text-xs text-fg-subtle">{paper.venue}</p>
              ) : null}
            </div>
          </div>
        );
      },
    },
    {
      id: "year",
      header: "Year",
      align: "right",
      sortValue: (paper) => paper.year,
      className: "w-20 text-fg-muted",
      cell: (paper) => paper.year ?? "—",
    },
    {
      id: "identifiers",
      header: "Identifiers",
      sortValue: (paper) => identifierText(paper),
      className: "max-w-[16rem] text-[0.8125rem] text-fg-muted",
      cell: (paper) => <span className="break-words">{identifierText(paper) || "—"}</span>,
    },
    {
      id: "added",
      header: "Added",
      sortValue: (paper) => paper.created_at,
      className: "whitespace-nowrap text-[0.8125rem] text-fg-muted",
      cell: (paper) => (
        <span title={formatDate(paper.created_at)}>{formatRelative(paper.created_at)}</span>
      ),
    },
  ];
}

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
  const shown = papers.data?.items.length ?? 0;

  return (
    <div className="grid gap-6">
      <PageHeader
        title="Library"
        description="Every paper uploaded to this workspace. Select papers into a project to search and ask questions about them."
      />
      {can("write_library") ? <UploadPanel workspaceId={workspaceId} /> : null}
      <Panel
        title="Papers"
        description={
          shown > 0
            ? `Showing ${offset + 1}–${offset + shown}, newest first.`
            : "Papers appear here once uploaded."
        }
        actions={papers.isFetching && !papers.isPending ? <Spinner label="Refreshing" /> : null}
        flush
      >
        {papers.isPending || papers.isError ? (
          <div className="px-5 py-3">
            <QueryState query={papers} what="papers">
              {() => null}
            </QueryState>
          </div>
        ) : (
          <PaperList
            workspaceId={workspaceId}
            items={papers.data.items}
            offset={offset}
            onOffset={setOffset}
          />
        )}
      </Panel>
    </div>
  );
}

function PaperList({
  workspaceId,
  items,
  offset,
  onOffset,
}: {
  workspaceId: string;
  items: Paper[];
  offset: number;
  onOffset: (offset: number) => void;
}) {
  if (items.length === 0 && offset === 0) {
    return (
      <div className="p-5">
        <EmptyState title="No papers yet" icon={FileText}>
          <p>
            Upload a PDF above. It is read, its claims and results are extracted and checked against
            the text, and it becomes searchable.
          </p>
        </EmptyState>
      </div>
    );
  }
  return (
    <>
      <DataTable
        caption="Papers in the library"
        columns={paperColumns(workspaceId)}
        rows={items}
        rowKey={(paper) => paper.id}
        empty={<p className="m-0 text-[0.8125rem] text-fg-muted">No more papers.</p>}
      />
      <div className="flex items-center justify-between gap-3 border-t border-border px-5 py-3">
        <p className="m-0 text-xs text-fg-subtle">
          {items.length < PAGE ? "End of the library." : `${PAGE} papers per page.`}
        </p>
        <div className="flex items-center gap-2">
          <Button
            size="sm"
            disabled={offset === 0}
            onClick={() => onOffset(Math.max(0, offset - PAGE))}
          >
            <ChevronLeft />
            Previous
          </Button>
          <Button size="sm" disabled={items.length < PAGE} onClick={() => onOffset(offset + PAGE)}>
            Next
            <ChevronRight />
          </Button>
        </div>
      </div>
    </>
  );
}
