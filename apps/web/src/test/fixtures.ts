import type {
  AnswerCitation,
  ClaimSummary,
  Community,
  CommunityDetail,
  Comparability,
  ComparedResult,
  EvidenceLink,
  GraphEdge,
  GraphNode,
  GraphRagBuild,
  GraphRagStatus,
  IngestionJob,
  Me,
  Paper,
  PaperVersion,
  Project,
  ProjectResult,
  ProjectResultTable,
  Relationship,
  ResearchRun,
  Workspace,
} from "@research/api-client";

/** A stable, readable UUID: id(7) → "00000000-0000-4000-8000-000000000007". */
export function id(n: number): string {
  return `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
}

export const ORG = id(1);
export const W = id(2);
export const CREATED = "2026-11-02T10:00:00Z";

export function me(overrides: Partial<Me> = {}): Me {
  return {
    user_id: id(3),
    tenant_id: id(4),
    display_name: "Alice Researcher",
    roles: [
      {
        organization_id: ORG,
        organization_name: "Vision Lab",
        role: "workspace_owner",
        permissions: [
          "manage_projects",
          "manage_workspaces",
          "read",
          "review",
          "write_claims",
          "write_library",
        ],
      },
    ],
    ...overrides,
  };
}

export function workspace(overrides: Partial<Workspace> = {}): Workspace {
  return {
    id: W,
    organization_id: ORG,
    name: "World models",
    status: "active",
    created_at: CREATED,
    ...overrides,
  };
}

export function paper(overrides: Partial<Paper> = {}): Paper {
  return {
    id: id(10),
    workspace_id: W,
    title: "WorldSim: Long-Horizon Video World Models",
    publication_type: "preprint",
    venue: null,
    year: 2025,
    retraction_status: "none",
    license: null,
    access_basis: "uploaded_by_user",
    redistribution_allowed: false,
    identifiers: [{ scheme: "arxiv_id", value: "2501.00001" }],
    created_at: CREATED,
    ...overrides,
  };
}

export function version(overrides: Partial<PaperVersion> = {}): PaperVersion {
  return {
    id: id(11),
    workspace_id: W,
    paper_id: id(10),
    version_label: "v1",
    version_kind: "preprint",
    source: "user_upload",
    released_at: null,
    supersedes_version_id: null,
    content_hash: "ab".repeat(32),
    created_at: CREATED,
    ...overrides,
  };
}

export function job(overrides: Partial<IngestionJob> = {}): IngestionJob {
  return {
    id: id(20),
    workspace_id: W,
    paper_version_id: id(11),
    asset_id: id(12),
    state: "UPLOADED",
    failed_stage: null,
    failure_class: null,
    attempt_count: 0,
    error: null,
    stage_outputs: {},
    available_at: CREATED,
    finished_at: null,
    created_at: CREATED,
    ...overrides,
  };
}

export function claim(overrides: Partial<ClaimSummary> = {}): ClaimSummary {
  return {
    id: id(30),
    workspace_id: W,
    project_id: null,
    paper_version_id: id(11),
    claim_type: "empirical_finding",
    proposition: "WorldSim keeps scenes consistent for 500 frames.",
    epistemic_status: "author_reported",
    qualifiers: [],
    origin: "extracted",
    review_status: "machine_verified",
    accepted: true,
    superseded_by_id: null,
    created_at: CREATED,
    ...overrides,
  };
}

export function evidenceLink(spanId: string): EvidenceLink {
  return {
    id: `${spanId.slice(0, -4)}9999`,
    evidence_span_id: spanId,
    evidence_role: "support",
    verification_status: "locator_verified",
    verification_details: {},
    verifier_kind: "code",
    verifier_id: null,
    checked_at: CREATED,
  };
}

export function relationship(overrides: Partial<Relationship> = {}): Relationship {
  return {
    id: id(40),
    subject_type: "paper",
    subject_id: id(10),
    subject_label: "WorldSim: Long-Horizon Video World Models",
    predicate: "USES_DATASET",
    object_type: "entity",
    object_id: id(50),
    object_label: "BAIR Robot Pushing",
    qualifiers: {},
    basis: "evidence",
    inference_rule: null,
    inference_inputs: null,
    review_status: "machine_verified",
    reviewer_id: null,
    origin: "extracted",
    extraction_run_id: null,
    paper_version_id: id(11),
    derivation: null,
    created_at: CREATED,
    row_version: 1,
    evidence: [evidenceLink(id(60))],
    ...overrides,
  };
}

export function node(overrides: Partial<GraphNode> = {}): GraphNode {
  return {
    id: id(70),
    node_type: "paper",
    canonical_id: id(10),
    label: "WorldSim: Long-Horizon Video World Models",
    paper_id: id(10),
    properties: {},
    ...overrides,
  };
}

export function edge(overrides: Partial<GraphEdge> = {}): GraphEdge {
  return {
    id: id(80),
    predicate: "USES_DATASET",
    source_node_id: id(70),
    target_node_id: id(71),
    basis: "evidence",
    review_status: "machine_verified",
    relationship_id: id(40),
    citation_id: null,
    record_type: null,
    record_id: null,
    paper_id: id(10),
    qualifiers: {},
    evidence_span_ids: [id(60)],
    ...overrides,
  };
}

export const P = id(90);

export function project(overrides: Partial<Project> = {}): Project {
  return {
    id: P,
    workspace_id: W,
    name: "Video prediction survey",
    description: null,
    research_focus: "Long-horizon consistency",
    status: "active",
    created_at: CREATED,
    ...overrides,
  };
}

export function citation(overrides: Partial<AnswerCitation> = {}): AnswerCitation {
  return {
    number: 1,
    span_id: id(60),
    passage: "p1",
    paper_id: id(10),
    paper_title: "WorldSim: Long-Horizon Video World Models",
    paper_version_id: id(11),
    version_label: "v1",
    retraction_status: "none",
    asset_id: id(12),
    parse_run_id: id(13),
    span_kind: "table_cell",
    section: "4 Experiments",
    page_start: 6,
    page_end: 6,
    exact_text: "WorldSim reaches an FVD of 95.1 on BAIR Robot Pushing.",
    display_text: "WorldSim reaches an FVD of 95.1 on BAIR Robot Pushing.",
    verification_status: "locator_verified",
    layers: {},
    ...overrides,
  };
}

export function run(overrides: Partial<ResearchRun> = {}): ResearchRun {
  return {
    id: id(100),
    project_id: P,
    status: "succeeded",
    question: "Which FVD does WorldSim report on BAIR?",
    created_at: CREATED,
    finished_at: CREATED,
    error: null,
    versions: {},
    answer: {
      status: "partially_answered",
      text: "WorldSim reports an FVD of 95.1 on BAIR Robot Pushing [1].",
      statements: [
        {
          ordinal: 0,
          text: "WorldSim reports an FVD of 95.1 on BAIR Robot Pushing.",
          basis: "verbatim",
          citations: [1],
          results: [],
        },
      ],
      citations: [citation()],
      unsupported: [
        {
          text: "WorldSim is the best model on every benchmark.",
          reasons: ["not_supported"],
          quotes: [],
          problems: [],
          numeric: null,
          support: null,
        },
      ],
      note: "Part of the question could not be answered from these papers.",
      coverage: {
        corpus_snapshot_id: "snapshot-1",
        papers_in_scope: 3,
        papers_indexed: 3,
        paper_versions_indexed: 3,
        retrieval_mode: "hybrid",
        queries: ["WorldSim FVD BAIR"],
        passages_considered: 12,
        paths: ["text"],
        path_reasons: {},
        communities: [],
        limitations: ["Figures are not searched."],
      },
      comparisons: [],
      usage: { input_tokens: 1200, output_tokens: 300, cost_estimate_usd: null },
    },
    ...overrides,
  };
}

const FVD = { id: id(110), entity_type: "metric" as const, canonical_name: "FVD" };

export function projectResult(overrides: Partial<ProjectResult> = {}): ProjectResult {
  return {
    id: id(120),
    paper_version_id: id(11),
    experiment: {
      id: id(121),
      label: "BAIR, 256 px",
      review_status: "machine_verified",
      conditions: [
        {
          key: "dataset",
          value_text: "BAIR Robot Pushing",
          unit: null,
          value_source: "stated",
          evidence_span_id: null,
          inference_basis: null,
        },
        {
          key: "resolution",
          value_text: "256",
          unit: "px",
          value_source: "stated",
          evidence_span_id: null,
          inference_basis: null,
        },
      ],
    },
    subject: { id: id(130), entity_type: "method", canonical_name: "WorldSim" },
    metric: FVD,
    value_text: "95.1",
    value_numeric: 95.1,
    unit: null,
    direction: "lower_is_better",
    value_origin: "own_measurement",
    value_matches_evidence: true,
    extraction_run_id: null,
    origin: "extracted",
    review_status: "machine_verified",
    evidence: [evidenceLink(id(61))],
    paper_id: id(10),
    paper_title: "WorldSim: Long-Horizon Video World Models",
    version_label: "v1",
    comparability: null,
    ...overrides,
  };
}

export function resultTable(referenceId: string | null): ProjectResultTable {
  const caveats: Comparability = {
    level: "comparable_with_caveats",
    metric_family: "distributional",
    same_metric: true,
    differing: [],
    unconfirmed: ["resolution"],
    non_key_differences: [],
    inferred_differences: ["dataset"],
    flags: ["conditions_unreviewed"],
  };
  const pushsim = projectResult({
    id: id(140),
    paper_version_id: id(15),
    paper_id: id(14),
    paper_title: "PushSim: Video Prediction for Robot Pushing",
    subject: { id: id(131), entity_type: "method", canonical_name: "PushSim" },
    value_text: "88.2",
    value_numeric: 88.2,
    review_status: "proposed",
    experiment: {
      id: id(141),
      label: "BAIR",
      review_status: "proposed",
      conditions: [
        {
          key: "dataset",
          value_text: "BAIR",
          unit: null,
          value_source: "inferred",
          evidence_span_id: null,
          inference_basis: "table caption",
        },
      ],
    },
    comparability: referenceId === id(120) ? caveats : null,
  });
  return {
    metrics: [{ metric: FVD, result_count: 2 }],
    metric: FVD,
    reference_result_id: referenceId,
    items: [pushsim, projectResult()],
  };
}

// ---------------------------------------------------------------------- themes
export const BUILD = id(200);
export const DRIVING = id(210);
export const LANEGEN_GROUP = id(211);

export function build(overrides: Partial<GraphRagBuild> = {}): GraphRagBuild {
  return {
    id: BUILD,
    version: 1,
    status: "current",
    projection_version_id: id(201),
    configuration: { review_policy: "accepted" },
    versions: {
      adapter: "graphrag-adapter-1",
      algorithm: "louvain-1",
      reporter: { reporter: "extractive-1", model: null },
    },
    counts: { communities: 3, nodes: 20, links: 18 },
    usage: { model_reports: 0, extractive_reports: 3 },
    error: null,
    created_at: CREATED,
    started_at: CREATED,
    finished_at: CREATED,
    stale_since: null,
    ...overrides,
  };
}

export function themeIndex(overrides: Partial<GraphRagStatus> = {}): GraphRagStatus {
  const current = build();
  return {
    current,
    active: null,
    builds: [current],
    stale: false,
    levels: [
      { level: 0, communities: 2 },
      { level: 1, communities: 1 },
    ],
    ...overrides,
  };
}

export function community(overrides: Partial<Community> = {}): Community {
  return {
    id: DRIVING,
    index_id: BUILD,
    level: 0,
    parent_id: null,
    ordinal: 0,
    title: "nuScenes, FVD, video generation",
    summary: "3 papers and 4 entities. Datasets: nuScenes.",
    report_kind: "extractive",
    paper_count: 3,
    entity_count: 4,
    weight: 6.5,
    findings: [
      {
        text: "3 papers in this community mention the dataset nuScenes: LaneGen, CityRoll and TrafficTwin.",
        relationship_ids: [],
        citation_ids: [],
        evidence_span_ids: [id(220), id(221)],
        paper_ids: [id(230), id(231)],
      },
    ],
    ...overrides,
  };
}

export function communityDetail(overrides: Partial<CommunityDetail> = {}): CommunityDetail {
  return {
    ...community(),
    index_version: 1,
    members: [
      {
        node_type: "paper",
        canonical_id: id(230),
        label: "LaneGen: Lane-Aware Driving Video Generation",
        entity_type: null,
        weight: 2.5,
      },
      {
        node_type: "paper",
        canonical_id: id(231),
        label: "CityRoll: Generating City Drives at Scale",
        entity_type: null,
        weight: 1.5,
      },
      {
        node_type: "entity",
        canonical_id: id(240),
        label: "nuScenes",
        entity_type: "dataset",
        weight: 1.5,
      },
    ],
    parent: null,
    children: [{ id: LANEGEN_GROUP, level: 1, title: "LaneGen" }],
    ...overrides,
  };
}

export function comparedResult(overrides: Partial<ComparedResult> = {}): ComparedResult {
  return {
    result_id: id(250),
    paper_id: id(10),
    paper_title: "WorldSim: Long-Horizon Video World Models",
    paper_version_id: id(11),
    version_label: "v1",
    subject: "WorldSim",
    value_text: "95.1",
    value_numeric: "95.1",
    unit: null,
    direction: "lower_is_better",
    value_origin: "own_measurement",
    review_status: "machine_verified",
    conditions_accepted: true,
    conditions: [
      { key: "dataset", value_text: "BAIR Robot Pushing", unit: null, value_source: "stated" },
    ],
    evidence_span_ids: [id(60)],
    reference: true,
    comparability: null,
    ...overrides,
  };
}
