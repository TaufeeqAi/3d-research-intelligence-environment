import type { DocumentSection, EvidenceSpan } from "@research/api-client";
import { Notice } from "@research/ui";
import { useQueries, useQuery } from "@tanstack/react-query";
import { lazy, Suspense, useState } from "react";
import { Link, Navigate, useParams, useSearchParams } from "react-router";

import { ReviewBadge } from "../../components/Badges";
import { QueryState } from "../../components/QueryState";
import { errorMessage, unwrap } from "../../lib/api";
import { humanize, VERIFICATION } from "../../lib/format";
import { useVersionNames } from "../../lib/hooks";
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
    <Link to={paths.paper(workspaceId, name.paper_id, { version: versionId })}>
      {name.paper_title} · {name.version_label}
    </Link>
  ) : null;

  return (
    <div className="reader">
      <aside className="reader__outline" aria-label="Sections">
        <h2 className="small-heading">Sections</h2>
        {structure.data ? (
          <SectionList sections={structure.data.sections} current={page} onSelect={goTo} />
        ) : (
          <p className="muted small">
            {parseRuns.isPending || structure.isPending ? "Loading…" : "No sections were read."}
          </p>
        )}
      </aside>
      <section className="reader__document" aria-label="Document">
        <div className="reader__toolbar">
          <div className="reader__title">{paperLink}</div>
          <div className="toolbar-group" role="group" aria-label="Pages">
            <button type="button" onClick={() => goTo(page - 1)} disabled={page <= 1}>
              Previous page
            </button>
            <label className="field field--inline">
              <span>Page</span>
              <input
                type="number"
                min={1}
                max={pageCount ?? undefined}
                value={page}
                onChange={(event) => goTo(Number(event.target.value) || 1)}
                className="input--narrow"
              />
              {pageCount ? <span className="muted">of {pageCount}</span> : null}
            </label>
            <button
              type="button"
              onClick={() => goTo(page + 1)}
              disabled={pageCount !== null && page >= pageCount}
            >
              Next page
            </button>
          </div>
          <div className="toolbar-group" role="group" aria-label="Zoom">
            <button
              type="button"
              onClick={() => setZoom(Math.max(0.5, zoom - ZOOM_STEP))}
              aria-label="Zoom out"
            >
              −
            </button>
            <button type="button" onClick={() => setZoom(1)}>
              {zoom === 1 ? "Fit width" : `${Math.round(zoom * 100)}%`}
            </button>
            <button
              type="button"
              onClick={() => setZoom(Math.min(3, zoom + ZOOM_STEP))}
              aria-label="Zoom in"
            >
              +
            </button>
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
          <Suspense fallback={<p className="loading">Loading the PDF viewer…</p>}>
            <PdfDocument
              data={pdf.data}
              pageNumber={page}
              zoom={zoom}
              highlights={boxesOnPage(focus, page)}
              onPageCount={setPageCount}
            />
          </Suspense>
        ) : (
          <p className="loading">Loading the PDF…</p>
        )}
      </section>
      <aside className="reader__evidence" aria-label="Evidence">
        {spanId ? (
          <QueryState query={resolution} what="evidence span">
            {(found) => (
              <SpanDetails
                span={found.span}
                rules={found.rules}
                resolved={found.resolved}
                onShow={() => goTo(found.span.page_start)}
              />
            )}
          </QueryState>
        ) : claimId ? (
          <QueryState query={claim} what="claim">
            {(found) => (
              <div className="stack-sm">
                <h2 className="small-heading">Claim</h2>
                <p>{found.proposition}</p>
                <ReviewBadge status={found.review_status} />
                <h3 className="small-heading">Evidence</h3>
                {found.evidence.length === 0 ? <p className="muted">No evidence span.</p> : null}
                {found.evidence.map((link, index) => {
                  const span = claimSpans[index]?.data;
                  return (
                    <div key={link.id} className="evidence-card">
                      <p className="muted small">
                        {humanize(link.evidence_role)} ·{" "}
                        {VERIFICATION[link.verification_status] ?? link.verification_status}
                      </p>
                      {span ? (
                        <>
                          <blockquote>{span.exact_text}</blockquote>
                          <button type="button" onClick={() => goTo(span.page_start)}>
                            Show on page {span.page_start}
                          </button>
                        </>
                      ) : (
                        <p className="loading">Loading…</p>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </QueryState>
        ) : (
          <p className="muted small">
            Open a claim, result or answer citation with “Open in PDF” to see its evidence
            highlighted here.
          </p>
        )}
      </aside>
    </div>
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
  if (titled.length === 0) return <p className="muted small">No section headings were read.</p>;
  return (
    <ol className="outline">
      {titled.map((section) => (
        <li key={section.id} style={{ paddingLeft: `${Math.max(0, section.level - 1) * 12}px` }}>
          <button
            type="button"
            className="outline__item"
            aria-current={section.page_start === current ? "true" : undefined}
            onClick={() => onSelect(section.page_start!)}
          >
            <span>{section.heading_text}</span>
            <span className="muted small">p. {section.page_start}</span>
          </button>
        </li>
      ))}
    </ol>
  );
}

function SpanDetails({
  span,
  rules,
  resolved,
  onShow,
}: {
  span: EvidenceSpan;
  rules: { rule: string; passed: boolean; reason?: string | null }[];
  resolved: boolean;
  onShow: () => void;
}) {
  const pages =
    span.page_start === span.page_end
      ? `page ${span.page_start}`
      : `pages ${span.page_start}–${span.page_end}`;
  return (
    <div className="stack-sm">
      <h2 className="small-heading">Evidence span</h2>
      <blockquote>{span.exact_text}</blockquote>
      <p className="muted small">
        {humanize(span.span_kind)} on {pages}
      </p>
      <button type="button" onClick={onShow}>
        Show on {pages}
      </button>
      <h3 className="small-heading">Location checks</h3>
      <p className="small">
        {resolved
          ? "The span was found where it says it is."
          : "Not every check passed; read the span with care."}
      </p>
      <ul className="checks">
        {rules.map((rule) => (
          <li key={rule.rule} className={rule.passed ? "check check--ok" : "check check--failed"}>
            <span>{rule.passed ? "Passed" : "Failed"}</span> {rule.rule}
            {rule.reason ? <span className="muted small"> — {rule.reason}</span> : null}
          </li>
        ))}
      </ul>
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
