/**
 * The research world the stub API serves: the web app's own test fixtures
 * (apps/web/src/test/fixtures.ts, loaded by Node with its types stripped), plus the reader's
 * records and a PDF whose text the evidence span quotes.
 */

import { Buffer } from "node:buffer";
import { createHash } from "node:crypto";

import {
  CREATED,
  citation,
  graphScene,
  id,
  job,
  me,
  P,
  paper,
  project,
  run,
  sceneEdge,
  sceneNode,
  semanticLayout,
  version,
  versionSummary,
  W,
  workspace,
} from "../../../web/src/test/fixtures.ts";
import { lineBox, samplePdf } from "./pdf.mjs";

export { P, W };

/** The registered user of the development sign-in. */
export const SUBJECT = "researcher";

export const PAPER = id(10);
export const VERSION = id(11);
export const ASSET = id(12);
export const PARSE_RUN = id(13);
export const SECTION = id(14);
export const SPAN = id(60);

/** What an upload creates. */
export const UPLOADED_PAPER = id(700);
export const UPLOADED_VERSION = id(701);
export const UPLOADED_ASSET = id(702);
export const UPLOADED_JOB = id(703);

export const QUESTION = "Which FVD does WorldSim report on BAIR?";
export const EVIDENCE_TEXT = "WorldSim reaches an FVD of 95.1 on BAIR Robot Pushing.";

const PAGE_LINES = ["WorldSim: Long-Horizon Video World Models", "4 Experiments", EVIDENCE_TEXT];
const EVIDENCE_LINE = 2;

/** The paper's PDF: what the reader renders and the upload journey sends. */
export const PAPER_PDF = samplePdf(PAGE_LINES);

function sha256(bytes) {
  return createHash("sha256").update(bytes).digest("hex");
}

export function account() {
  return me();
}

export function workspaces() {
  return { items: [workspace()] };
}

export function theWorkspace() {
  return workspace();
}

export function overview(uploaded) {
  return {
    papers: uploaded ? 2 : 1,
    paper_versions: uploaded ? 2 : 1,
    projects: 1,
    entities: 2,
    ingestion: { COMPLETED: uploaded ? 2 : 1 },
    claims: { proposed: 1 },
    results: {},
    relationships: {},
    conflicts: {},
    hypotheses: {},
  };
}

export function uploadedPaper(title) {
  return paper({ id: UPLOADED_PAPER, title, identifiers: [] });
}

export function papers(uploadedTitle) {
  return {
    items: uploadedTitle ? [paper(), uploadedPaper(uploadedTitle)] : [paper()],
  };
}

function primaryAsset(assetId, bytes) {
  return {
    id: assetId,
    asset_kind: "primary_pdf",
    sha256: sha256(bytes),
    byte_size: bytes.length,
    media_type: "application/pdf",
    page_count: 1,
    origin_url: null,
  };
}

export function paperVersion() {
  return version({ primary_asset: primaryAsset(ASSET, PAPER_PDF) });
}

export function versionSummaries() {
  return { items: [versionSummary()] };
}

/** The upload's answer, before ingestion has started. */
export function upload(bytes) {
  return {
    paper_id: UPLOADED_PAPER,
    version: version({
      id: UPLOADED_VERSION,
      paper_id: UPLOADED_PAPER,
      content_hash: sha256(bytes),
      primary_asset: primaryAsset(UPLOADED_ASSET, bytes),
    }),
    job: uploadJob("UPLOADED"),
    created: true,
  };
}

/** The upload's ingestion job in a given state. */
export function uploadJob(state) {
  const finished = ["COMPLETED", "FAILED", "CANCELLED"].includes(state);
  return job({
    id: UPLOADED_JOB,
    paper_version_id: UPLOADED_VERSION,
    asset_id: UPLOADED_ASSET,
    state,
    finished_at: finished ? CREATED : null,
  });
}

/** Ingestion moves on one stage each time the app asks. */
export const INGESTION_STAGES = ["VALIDATING", "PARSING", "INDEXING", "COMPLETED"];

export function jobs(uploadedState) {
  const done = job({ state: "COMPLETED", finished_at: CREATED });
  return { items: uploadedState ? [uploadJob(uploadedState), done] : [done] };
}

export function projects() {
  return { items: [project()] };
}

/** Nothing in the workspace is being deleted. */
export function deletions() {
  return { items: [] };
}

export function projectPapers() {
  return { items: [paper()] };
}

export function parseRuns() {
  return { items: [parseRun()] };
}

function parseRun() {
  return {
    id: PARSE_RUN,
    workspace_id: W,
    paper_version_id: VERSION,
    asset_id: ASSET,
    parser_name: "builtin-pdf",
    parser_version: "1",
    parser_config_hash: null,
    output_hash: null,
    status: "succeeded",
    page_coordinate_system: "pdf_points_origin_top_left",
    page_count: 1,
    created_at: CREATED,
  };
}

export function structure() {
  return {
    parse_run: parseRun(),
    sections: [
      {
        id: SECTION,
        parent_section_id: null,
        ordinal: 0,
        heading_text: "4 Experiments",
        level: 1,
        section_kind: "experiments",
        page_start: 1,
        page_end: 1,
      },
    ],
    tables: [],
    figures: [],
  };
}

export function evidenceSpan() {
  return {
    id: SPAN,
    workspace_id: W,
    paper_version_id: VERSION,
    asset_id: ASSET,
    parse_run_id: PARSE_RUN,
    span_kind: "text",
    section_id: SECTION,
    page_start: 1,
    page_end: 1,
    char_start: 0,
    char_end: EVIDENCE_TEXT.length,
    table_id: null,
    cell_refs: null,
    bounding_boxes: [lineBox(EVIDENCE_LINE, EVIDENCE_TEXT)],
    exact_text: EVIDENCE_TEXT,
    normalized_text: EVIDENCE_TEXT.toLowerCase(),
    content_hash: sha256(Buffer.from(EVIDENCE_TEXT)),
    created_at: CREATED,
  };
}

export function spanResolution() {
  return { span: evidenceSpan(), resolved: true, rules: [], notices: [] };
}

/** The finished research run: its one citation points at the span on page 1. */
export function answeredRun() {
  const answered = run({ question: QUESTION });
  return {
    ...answered,
    answer: {
      ...answered.answer,
      citations: [
        citation({
          span_kind: "text",
          page_start: 1,
          page_end: 1,
          exact_text: EVIDENCE_TEXT,
          display_text: EVIDENCE_TEXT,
        }),
      ],
    },
  };
}

/** The events of a streamed research run, as the API sends them. */
export function researchRunEvents() {
  const answered = answeredRun();
  return [
    { event: "started", data: { run_id: answered.id, papers_in_scope: 1 } },
    {
      event: "retrieved",
      data: { passages: 4, mode: "hybrid", queries: [QUESTION], paths: ["text"] },
    },
    { event: "drafted", data: { statements: 1 } },
    { event: "checked", data: { supported: 1, unsupported: 1 } },
    { event: "completed", data: answered },
  ];
}

export function researchRuns(asked) {
  return { items: asked ? [answeredRun()] : [] };
}

export function scene() {
  const paperNode = sceneNode();
  const dataset = sceneNode({
    id: id(71),
    kind: "dataset",
    node_type: "entity",
    canonical_id: id(31),
    label: "BAIR Robot Pushing",
    paper_id: null,
    year: null,
    first_year: null,
    venue: null,
  });
  return graphScene({ nodes: [paperNode, dataset], edges: [sceneEdge()] });
}

export function semantic() {
  return semanticLayout();
}
