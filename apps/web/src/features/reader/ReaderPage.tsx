import type { DocumentSection, EvidenceSpan } from "@research/api-client";
import {
  Button,
  cn,
  EmptyState,
  Input,
  Notice,
  Separator,
  Skeleton,
  Spinner,
  Tooltip,
} from "@research/ui";
import { useQueries, useQuery } from "@tanstack/react-query";
import {
  ChevronLeft,
  ChevronRight,
  CircleCheck,
  CircleX,
  Crosshair,
  FileSearch,
  FileText,
  ListTree,
  Quote,
  ShieldCheck,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { lazy, Suspense, useId, useState, type ReactNode } from "react";
import { Link, Navigate, useParams, useSearchParams } from "react-router";

import { ReviewBadge } from "../../components/Badges";
import { QueryState } from "../../components/QueryState";
import { errorMessage, unwrap } from "../../lib/api";
import { humanize, VERIFICATION } from "../../lib/format";
import { useVersionNames } from "../../lib/hooks";
import { isOverImage, OVER_IMAGE_WARNING, SPAN_NOTICE } from "../../lib/visibility";
import { paths } from "../../routes";
import { useApi } from "../../session";
import { boxesOnPage } from "./geometry";

// pdf.js is large: it is loaded when a paper is opened, not with the rest of the app.
const PdfDocument = lazy(() => import("./PdfDocument"));

const ZOOM_STEP = 0.25;

/** The PDF of a paper version, opened at an evidence span or a claim's evidence. */
export function ReaderPage() {
  const { workspaceId = "", versionId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const api = useApi();
  const spanId = params.get("span");
  const claimId = params.get("claim");
  const [zoom, setZoom] = useState(1);
  const [pageCount, setPageCount] = useState<number | null>(null);
  const pageInput = useId();
  const names = useVersionNames(workspaceId, [versionId]);
  const name = names.data?.get(versionId);

  const version = useQuery({
    queryKey: ["w", workspaceId, "version", versionId],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/paper-versions/{version_id}", {
          params: { path: { workspace_id: workspaceId, version_id: versionId } },
        }),
      ),
  });
  const parseRuns = useQuery({
    queryKey: ["w", workspaceId, "version", versionId, "parse-runs"],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/paper-versions/{version_id}/parse-runs", {
          params: { path: { workspace_id: workspaceId, version_id: versionId } },
        }),
      ),
  });
  const parseRun = (parseRuns.data?.items ?? []).filter((run) => run.status !== "failed").at(-1);
  const structure = useQuery({
    queryKey: ["w", workspaceId, "structure", parseRun?.id],
    enabled: Boolean(parseRun),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/parse-runs/{parse_run_id}/structure", {
          params: { path: { workspace_id: workspaceId, parse_run_id: parseRun!.id } },
        }),
      ),
  });
  const resolution = useQuery({
    queryKey: ["w", workspaceId, "span", spanId, "resolution"],
    enabled: Boolean(spanId),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/spans/{span_id}/resolution", {
          params: { path: { workspace_id: workspaceId, span_id: spanId! } },
        }),
      ),
  });
  const claim = useQuery({
    queryKey: ["w", workspaceId, "claim", claimId],
    enabled: Boolean(claimId),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/claims/{claim_id}", {
          params: { path: { workspace_id: workspaceId, claim_id: claimId! } },
        }),
      ),
  });
  const claimSpans = useQueries({
    queries: (claim.data?.evidence ?? []).map((link) => ({
      queryKey: ["w", workspaceId, "span", link.evidence_span_id],
      queryFn: () =>
        unwrap(
          api.GET("/api/v1/workspaces/{workspace_id}/spans/{span_id}", {
            params: { path: { workspace_id: workspaceId, span_id: link.evidence_span_id } },
          }),
        ),
    })),
  });
  const assetId = version.data?.primary_asset?.id;
  const pdf = useQuery({
    queryKey: ["w", workspaceId, "asset", assetId],
    enabled: Boolean(assetId),
    staleTime: Infinity,
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/assets/{asset_id}/content", {
          params: { path: { workspace_id: workspaceId, asset_id: assetId! } },
          parseAs: "arrayBuffer",
        }),
      ) as Promise<ArrayBuffer>,
  });

  const focus: EvidenceSpan[] = spanId
    ? resolution.data
      ? [resolution.data.span]
      : []
    : claimSpans.flatMap((result) => (result.data ? [result.data] : []));
  const page = Number(params.get("page")) || focus[0]?.page_start || 1;

  function goTo(next: number) {
    const bounded = Math.max(1, pageCount ? Math.min(pageCount, next) : next);
    const updated = new URLSearchParams(params);
    updated.set("page", String(bounded));
    setParams(updated, { replace: true });
  }

  const paperLink = name ? (
    <Link
      to={paths.paper(workspaceId, name.paper_id, { version: versionId })}
      className="block truncate font-medium text-fg hover:text-accent hover:no-underline"
      title={`${name.paper_title} · ${name.version_label}`}
    >
      {name.paper_title} <span className="font-normal text-fg-subtle">· {name.version_label}</span>
    </Link>
  ) : (
    <Skeleton className="h-4 w-64" />
  );

  return (
    <div className="grid items-start gap-4 xl:grid-cols-[13rem_minmax(0,1fr)_19rem]">
      <aside className={cn(PANE, "order-3 xl:order-none")} aria-label="Sections">
        <PaneHeading icon={<ListTree />}>Sections</PaneHeading>
        {structure.data ? (
          <SectionList sections={structure.data.sections} current={page} onSelect={goTo} />
        ) : parseRuns.isPending || structure.isPending ? (
          <div className="grid gap-2" aria-busy="true">
            <p className="sr-only">Loading…</p>
            {Array.from({ length: 6 }, (_, index) => (
              <Skeleton key={index} className="h-5" />
            ))}
          </div>
        ) : (
          <p className="m-0 text-xs text-fg-subtle">No sections were read.</p>
        )}
      </aside>
      <section className="order-1 grid min-w-0 gap-3 xl:order-none" aria-label="Document">
        <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 rounded-xl border border-border bg-surface px-3 py-2 shadow-card">
          <div className="flex min-w-0 flex-1 items-center gap-2">
            <FileText aria-hidden="true" className="size-4 shrink-0 text-fg-subtle" />
            <div className="min-w-0 flex-1 text-[0.8125rem]">{paperLink}</div>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <div className="flex items-center gap-1" role="group" aria-label="Pages">
              <Tooltip content="Previous page">
                <Button
                  variant="ghost"
                  size="icon-sm"
                  onClick={() => goTo(page - 1)}
                  disabled={page <= 1}
                  aria-label="Previous page"
                >
                  <ChevronLeft />
                </Button>
              </Tooltip>
              <label htmlFor={pageInput} className="text-[0.8125rem] text-fg-muted">
                Page
              </label>
              <Input
                id={pageInput}
                type="number"
                min={1}
                max={pageCount ?? undefined}
                value={page}
                onChange={(event) => goTo(Number(event.target.value) || 1)}
                className="h-8 w-16 px-2 text-center tabular-nums"
              />
              {pageCount ? (
                <span className="text-[0.8125rem] whitespace-nowrap text-fg-muted">
                  of {pageCount}
                </span>
              ) : null}
              <Tooltip content="Next page">
                <Button
                  variant="ghost"
                  size="icon-sm"
                  onClick={() => goTo(page + 1)}
                  disabled={pageCount !== null && page >= pageCount}
                  aria-label="Next page"
                >
                  <ChevronRight />
                </Button>
              </Tooltip>
            </div>
            <Separator orientation="vertical" className="h-5" />
            <div className="flex items-center gap-1" role="group" aria-label="Zoom">
              <Tooltip content="Zoom out">
                <Button
                  variant="ghost"
                  size="icon-sm"
                  onClick={() => setZoom(Math.max(0.5, zoom - ZOOM_STEP))}
                  disabled={zoom <= 0.5}
                  aria-label="Zoom out"
                >
                  <ZoomOut />
                </Button>
              </Tooltip>
              <Button
                variant="ghost"
                size="sm"
                className="min-w-20 tabular-nums"
                onClick={() => setZoom(1)}
              >
                {zoom === 1 ? "Fit width" : `${Math.round(zoom * 100)}%`}
              </Button>
              <Tooltip content="Zoom in">
                <Button
                  variant="ghost"
                  size="icon-sm"
                  onClick={() => setZoom(Math.min(3, zoom + ZOOM_STEP))}
                  disabled={zoom >= 3}
                  aria-label="Zoom in"
                >
                  <ZoomIn />
                </Button>
              </Tooltip>
            </div>
          </div>
        </div>
        {version.isError ? (
          <Notice tone="error">{errorMessage(version.error)}</Notice>
        ) : version.data && !assetId ? (
          <Notice>This version has no stored file to show.</Notice>
        ) : pdf.isError ? (
          <Notice tone="error" title="The PDF could not be loaded">
            {errorMessage(pdf.error)}
          </Notice>
        ) : pdf.data ? (
          <Suspense fallback={<Loading>Loading the PDF viewer…</Loading>}>
            <PdfDocument
              data={pdf.data}
              pageNumber={page}
              zoom={zoom}
              highlights={boxesOnPage(focus, page)}
              onPageCount={setPageCount}
            />
          </Suspense>
        ) : (
          <Loading>Loading the PDF…</Loading>
        )}
      </section>
      <aside className={cn(PANE, "order-2 xl:order-none")} aria-label="Evidence">
        {spanId ? (
          <QueryState query={resolution} what="evidence span">
            {(found) => (
              <SpanDetails
                span={found.span}
                rules={found.rules}
                // A server older than this app does not send them.
                notices={found.notices ?? []}
                resolved={found.resolved}
                onShow={() => goTo(found.span.page_start)}
              />
            )}
          </QueryState>
        ) : claimId ? (
          <QueryState query={claim} what="claim">
            {(found) => (
              <div className="grid gap-3">
                <PaneHeading icon={<Quote />}>Claim</PaneHeading>
                <p className="m-0 text-[0.8125rem] leading-relaxed text-fg">{found.proposition}</p>
                <div>
                  <ReviewBadge status={found.review_status} />
                </div>
                <PaneHeading icon={<FileSearch />} as="h3">
                  Evidence
                </PaneHeading>
                {found.evidence.length === 0 ? (
                  <p className="m-0 text-xs text-fg-subtle">No evidence span.</p>
                ) : null}
                {found.evidence.map((link, index) => {
                  const span = claimSpans[index]?.data;
                  return (
                    <div key={link.id} className="grid gap-2 rounded-lg border border-border p-3">
                      <p className="m-0 flex flex-wrap items-center gap-1.5 text-xs text-fg-subtle">
                        <span className="capitalize">{humanize(link.evidence_role)}</span>
                        <span aria-hidden="true">·</span>
                        <span>
                          {VERIFICATION[link.verification_status] ?? link.verification_status}
                        </span>
                      </p>
                      {span ? (
                        <>
                          <blockquote className={QUOTE}>{span.exact_text}</blockquote>
                          {isOverImage(link.verification_details) ? (
                            <Notice tone="warning" className="px-3 py-2 text-xs">
                              {OVER_IMAGE_WARNING}
                            </Notice>
                          ) : null}
                          <Button
                            size="sm"
                            className="justify-self-start"
                            onClick={() => goTo(span.page_start)}
                          >
                            <Crosshair />
                            Show on page {span.page_start}
                          </Button>
                        </>
                      ) : (
                        <Loading>Loading…</Loading>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </QueryState>
        ) : (
          <EmptyState title="No evidence selected" icon={FileSearch} compact>
            <p>
              Open a claim, result or answer citation with “Open in PDF” to see its evidence
              highlighted here.
            </p>
          </EmptyState>
        )}
      </aside>
    </div>
  );
}

/** A side pane of the reader; on wide screens it stays in view while the page scrolls. */
const PANE =
  "min-w-0 rounded-xl border border-border bg-surface p-4 shadow-card xl:sticky xl:top-[4.5rem] xl:max-h-[calc(100vh-5.5rem)] xl:overflow-y-auto";

/** A quoted passage of a paper, marked like its highlight on the page. */
const QUOTE =
  "m-0 rounded-r-lg border-l-3 border-highlight-border bg-surface-2 px-3 py-2 text-[0.8125rem] leading-relaxed text-fg";

function PaneHeading({
  icon,
  children,
  as: Heading = "h2",
}: {
  icon: ReactNode;
  children: ReactNode;
  as?: "h2" | "h3";
}) {
  return (
    <Heading className="m-0 mb-2 flex items-center gap-1.5 text-[0.6875rem] font-semibold tracking-wide text-fg-subtle uppercase [&_svg]:size-3.5">
      {icon}
      {children}
    </Heading>
  );
}

function Loading({ children }: { children: ReactNode }) {
  return (
    <p className="m-0 flex items-center gap-2 py-4 text-[0.8125rem] text-fg-muted" aria-busy="true">
      <Spinner />
      {children}
    </p>
  );
}

function SectionList({
  sections,
  current,
  onSelect,
}: {
  sections: DocumentSection[];
  current: number;
  onSelect: (page: number) => void;
}) {
  const titled = sections.filter((section) => section.heading_text && section.page_start);
  if (titled.length === 0) {
    return <p className="m-0 text-xs text-fg-subtle">No section headings were read.</p>;
  }
  return (
    <ol className="m-0 grid list-none gap-0.5 p-0">
      {titled.map((section) => {
        const isCurrent = section.page_start === current;
        return (
          <li key={section.id} style={{ paddingLeft: `${Math.max(0, section.level - 1) * 12}px` }}>
            <button
              type="button"
              aria-current={isCurrent ? "true" : undefined}
              onClick={() => onSelect(section.page_start!)}
              className={cn(
                "flex w-full items-baseline justify-between gap-2 rounded-md px-2 py-1.5 text-left text-[0.8125rem]",
                isCurrent
                  ? "bg-accent-soft text-accent-soft-fg"
                  : "text-fg-muted hover:bg-surface-2 hover:text-fg",
              )}
            >
              <span className="min-w-0 break-words">{section.heading_text}</span>
              <span className="shrink-0 text-xs text-fg-subtle tabular-nums">
                p. {section.page_start}
              </span>
            </button>
          </li>
        );
      })}
    </ol>
  );
}

function SpanDetails({
  span,
  rules,
  notices,
  resolved,
  onShow,
}: {
  span: EvidenceSpan;
  rules: { rule: string; passed: boolean; reason?: string | null }[];
  notices: readonly string[];
  resolved: boolean;
  onShow: () => void;
}) {
  const pages =
    span.page_start === span.page_end
      ? `page ${span.page_start}`
      : `pages ${span.page_start}–${span.page_end}`;
  return (
    <div className="grid gap-3">
      <PaneHeading icon={<FileSearch />}>Evidence span</PaneHeading>
      <blockquote className={QUOTE}>{span.exact_text}</blockquote>
      <p className="m-0 text-xs text-fg-subtle">
        <span className="capitalize">{humanize(span.span_kind)}</span> on {pages}
      </p>
      {notices.map((notice) => (
        <Notice key={notice} tone="warning" className="px-3 py-2 text-xs">
          {SPAN_NOTICE[notice] ?? humanize(notice)}
        </Notice>
      ))}
      <Button size="sm" className="justify-self-start" onClick={onShow}>
        <Crosshair />
        Show on {pages}
      </Button>
      <div className="mt-2 border-t border-border pt-3">
        <PaneHeading icon={<ShieldCheck />} as="h3">
          Location checks
        </PaneHeading>
        <Notice tone={resolved ? "success" : "warning"} className="px-3 py-2 text-xs">
          {resolved
            ? "The span was found where it says it is."
            : "Not every check passed; read the span with care."}
        </Notice>
        <ul className="m-0 mt-3 grid list-none gap-1.5 p-0 text-xs">
          {rules.map((rule) => (
            <li key={rule.rule} className="flex items-start gap-1.5">
              {rule.passed ? (
                <CircleCheck aria-hidden="true" className="mt-px size-3.5 shrink-0 text-success" />
              ) : (
                <CircleX aria-hidden="true" className="mt-px size-3.5 shrink-0 text-danger" />
              )}
              <span className="min-w-0">
                <span className="sr-only">{rule.passed ? "Passed" : "Failed"} </span>
                <span className="text-fg">{rule.rule}</span>
                {rule.reason ? <span className="text-fg-subtle"> — {rule.reason}</span> : null}
              </span>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}

/** Finds a span's paper version, then opens the reader there. */
export function EvidenceRedirect() {
  const { workspaceId = "", spanId = "" } = useParams();
  const api = useApi();
  const span = useQuery({
    queryKey: ["w", workspaceId, "span", spanId],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/spans/{span_id}", {
          params: { path: { workspace_id: workspaceId, span_id: spanId } },
        }),
      ),
  });
  return (
    <QueryState query={span} what="evidence span">
      {(found) => (
        <Navigate
          replace
          to={paths.reader(workspaceId, found.paper_version_id, { span: spanId })}
        />
      )}
    </QueryState>
  );
}
