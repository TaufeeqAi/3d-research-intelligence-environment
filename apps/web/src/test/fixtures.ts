import type {
  AnswerCitation,
  ClaimSummary,
  Community,
  CommunityDetail,
  Comparability,
  ComparedResult,
  ConflictAssessmentDetail,
  CounterFinding,
  EvidenceLink,
  EvidenceQuote,
  GapAnalysis,
  GraphEdge,
  GraphEdgeEvidence,
  GraphNode,
  GraphScene,
  GraphSceneEdge,
  GraphSceneNode,
  GraphRagBuild,
  GraphRagStatus,
  Hypothesis,
  HypothesisDetail,
  IngestionJob,
  Me,
  Paper,
  PaperVersion,
  PaperVersionSummary,
  Project,
  ProjectResult,
  ProjectResultTable,
  Relationship,
  ResearchRun,
  SceneCommunity,
  SemanticLayout,
  Workspace,
} from "@research/api-client";

import type { FakeReply, FakeRequest } from "./fakeApi";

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
      counterevidence: {
        status: "completed",
        reason: null,
        judge: {
          provider: "builtin",
          model: "cue-rules",
          prompt_name: "cues",
          prompt_version: "1",
        },
        scope:
          "Only the indexed papers of this project were searched for counter-evidence; no other literature was searched.",
        papers_searched: 3,
        summary: "1 passage may contradict or qualify what was searched for.",
        searches: [
          {
            key: "0",
            statement: "WorldSim reports an FVD of 95.1 on BAIR Robot Pushing.",
            status: "found",
            note: null,
            passages_considered: 8,
            findings: [counterFinding()],
            unlocated: 0,
          },
        ],
        usage: null,
      },
    },
    ...overrides,
  };
}

export function counterFinding(overrides: Partial<CounterFinding> = {}): CounterFinding {
  return {
    relation: "qualifies",
    reason: "The passage says the number does not hold on long rollouts.",
    span_id: id(65),
    passage: "p7",
    paper_id: id(16),
    paper_title: "Long Rollouts of Latent Video Models",
    paper_version_id: id(17),
    version_label: "v1",
    retraction_status: "none",
    section: "1 Analysis",
    page_start: 1,
    page_end: 1,
    exact_text: "However, WorldSim drifts after sixty-four frames.",
    display_text: "However, WorldSim drifts after sixty-four frames.",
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

// ------------------------------------------------------------ research intelligence
export const ASSESSMENT = id(300);

export function assessment(
  overrides: Partial<ConflictAssessmentDetail> = {},
): ConflictAssessmentDetail {
  return {
    id: ASSESSMENT,
    project_id: P,
    side_a: { type: "result", id: id(120) },
    side_b: { type: "result", id: id(160) },
    origin: "system_detected",
    proposed_type: "insufficient_evidence",
    conflict_type: null,
    matching_conditions: [
      {
        key: "task",
        key_condition: true,
        a: { value: "video prediction", unit: null, source: "stated" },
        b: { value: "video prediction", unit: null, source: "stated" },
        confirmed: false,
      },
    ],
    differing_conditions: [
      {
        key: "resolution",
        key_condition: true,
        a: { value: "256", unit: "px", source: "stated" },
        b: { value: "64", unit: "px", source: "stated" },
        confirmed: false,
      },
    ],
    unknown_conditions: [
      {
        key: "dataset",
        key_condition: true,
        a: { value: "BAIR Robot Pushing", unit: null, source: "stated" },
        b: { value: "BAIR", unit: null, source: "inferred" },
        inferred_difference: true,
      },
    ],
    alternative_explanations: [
      {
        kind: "unreviewed_value",
        text: "The value in paper B has not been reviewed; it may have been read wrongly from the paper (an extraction artifact).",
        evidence_span_ids: [],
      },
    ],
    analysis: {
      rules: "conflict-rules-1",
      sides: {
        a: {
          type: "result",
          id: id(120),
          label: "WorldSim: FVD 95.1",
          paper_id: id(10),
          paper_title: "WorldSim: Long-Horizon Video World Models",
          paper_version_id: id(11),
          version_label: "v1",
          metric: "FVD",
          subject: "WorldSim",
          value_text: "95.1",
          unit: null,
          value_origin: "own_measurement",
          review_status: "machine_verified",
        },
        b: {
          type: "result",
          id: id(160),
          label: "WorldSim: FVD 120.0",
          paper_id: id(18),
          paper_title: "Revisiting WorldSim for Robot Pushing",
          paper_version_id: id(19),
          version_label: "v2",
          metric: "FVD",
          subject: "WorldSim",
          value_text: "120.0",
          unit: null,
          value_origin: "own_measurement",
          review_status: "proposed",
        },
      },
    },
    status: "candidate",
    decision: null,
    decision_rationale: null,
    decided_by: null,
    decided_at: null,
    supersedes_id: null,
    is_current: true,
    created_at: CREATED,
    created_by: null,
    updated_at: null,
    row_version: 1,
    evidence: [
      {
        id: id(310),
        side: "a",
        evidence_role: "support",
        span_id: id(61),
        paper_id: id(10),
        paper_title: "WorldSim: Long-Horizon Video World Models",
        version_label: "v1",
        page_start: 6,
        page_end: 6,
        exact_text: "WorldSim 95.1",
      },
      {
        id: id(311),
        side: "b",
        evidence_role: "support",
        span_id: id(62),
        paper_id: id(18),
        paper_title: "Revisiting WorldSim for Robot Pushing",
        version_label: "v2",
        page_start: 3,
        page_end: 3,
        exact_text: "WorldSim 120.0",
      },
    ],
    revisions: 1,
    ...overrides,
  };
}

export const GAP_RUN = id(400);

export function gapRun(overrides: Partial<GapAnalysis> = {}): GapAnalysis {
  return {
    id: GAP_RUN,
    project_id: P,
    status: "succeeded",
    created_at: CREATED,
    finished_at: CREATED,
    error: null,
    versions: { gap_rules: "gaps-1" },
    outputs: {
      rules: "gaps-1",
      metric: null,
      counts: {
        subjects: 2,
        settings: 2,
        metrics: 1,
        results: 3,
        papers_with_results: 2,
        filled_cells: 3,
        candidates: 1,
        truncated: false,
      },
      results_unplaced: 0,
      candidates: [
        {
          index: 0,
          subject_id: id(131),
          subject: "PushSim",
          setting: "Kinetics-600",
          metric_id: id(110),
          metric: "FVD",
          subject_settings: ["BAIR Robot Pushing"],
          subject_result_ids: [id(140)],
          other_subjects: ["WorldSim"],
          setting_result_ids: [id(150)],
          best: {
            result_id: id(150),
            subject: "WorldSim",
            value_text: "94.1",
            direction: "lower_is_better",
          },
          text_check: {
            query: "PushSim Kinetics-600",
            status: "no_mention_found",
            passages_searched: 5,
            mentions: [],
          },
        },
      ],
      note: null,
      coverage_record_id: id(410),
      scope: {
        corpus_snapshot_id: "snapshot-1",
        papers_in_scope: 3,
        papers_indexed: 3,
        paper_versions_indexed: 3,
        papers_with_results: 2,
        external_sources: [],
      },
      limitations: [
        "Only the papers of this project were searched.",
        "A missing result is a place to look, not evidence that nobody has done the work.",
      ],
    },
    ...overrides,
  };
}

export const HYPOTHESIS = id(500);

export function hypothesisDetail(overrides: Partial<HypothesisDetail> = {}): HypothesisDetail {
  return {
    id: HYPOTHESIS,
    project_id: P,
    origin: "system_generated",
    generating_run_id: id(501),
    statement: "PushSim reaches an FVD below 94.1 on Kinetics-600.",
    motivation: "PushSim reports FVD on BAIR Robot Pushing only.",
    null_hypothesis: "PushSim's FVD on Kinetics-600 is not lower than 94.1.",
    null_not_applicable_reason: null,
    assumptions: ["FVD is computed on 16-frame clips."],
    predicted_observation: "An FVD below 94.1 on Kinetics-600.",
    coverage_record_id: id(410),
    counterevidence_searched_at: CREATED,
    feasibility: {},
    basis: { kind: "gap", gap_run_id: GAP_RUN },
    status: "proposed",
    created_at: CREATED,
    created_by: null,
    updated_at: null,
    row_version: 1,
    evidence: [
      {
        id: id(510),
        evidence_role: "support",
        evidence_span_id: id(61),
        claim_id: null,
        result_id: id(150),
        note: "The best result reported on Kinetics-600.",
        label: "WorldSim: FVD 94.1",
        paper_title: "WorldSim: Long-Horizon Video World Models",
        version_label: "v1",
        page_start: 6,
        page_end: 6,
        created_at: CREATED,
      },
      {
        id: id(511),
        evidence_role: "context",
        evidence_span_id: id(65),
        claim_id: null,
        result_id: null,
        note: "Counter-evidence (qualifies): the number does not hold on long rollouts.",
        label: "However, WorldSim drifts after sixty-four frames.",
        paper_title: "Long Rollouts of Latent Video Models",
        version_label: "v1",
        page_start: 1,
        page_end: 1,
        created_at: CREATED,
      },
    ],
    criteria: [
      {
        id: id(530),
        observable_outcome: "PushSim's FVD on Kinetics-600 under the planned conditions",
        decision_rule: "Refuted if the FVD is 94.1 or higher, averaged over three seeds.",
        experiment_proposal_id: id(540),
        created_at: CREATED,
      },
    ],
    proposals: [
      {
        id: id(540),
        design_summary: "Train PushSim on Kinetics-600 and evaluate it as WorldSim was.",
        datasets: [{ name: "Kinetics-600" }],
        metrics: [{ name: "FVD", protocol: "16 frames at 64 px" }],
        controls: ["The same compute budget as WorldSim"],
        seeds: [1, 2, 3],
        compute_estimate: {},
        status: "draft",
        planned_conditions: [
          { key: "dataset", value_text: "Kinetics-600", unit: null, value_source: "planned" },
        ],
        baselines: [
          {
            id: id(550),
            baseline_entity_id: id(130),
            entity_name: "WorldSim",
            reported_result_id: id(150),
            result_label: "WorldSim: FVD 94.1",
            comparability: "comparable_with_caveats",
            comparison: {
              level: "comparable_with_caveats",
              metric_family: "distributional",
              same_metric: true,
              differing: [],
              unconfirmed: ["resolution"],
              non_key_differences: [],
              inferred_differences: [],
              flags: [],
            },
            notes: null,
          },
        ],
        created_at: CREATED,
      },
    ],
    coverage: {
      id: id(410),
      corpus_snapshot_id: "snapshot-1",
      queries: ["PushSim reaches an FVD below 94.1 on Kinetics-600."],
      retrieval_modes: ["hybrid"],
      external_sources: [],
      papers_considered: 3,
      limitations:
        "Only the indexed papers of this project were searched for counter-evidence; no other literature was searched.",
      created_at: CREATED,
    },
    reviews: [],
    missing_for_review: [],
    ...overrides,
  };
}

/** The list form of a hypothesis. */
export function hypothesis(overrides: Partial<Hypothesis> = {}): Hypothesis {
  const detail = hypothesisDetail();
  const summary: Hypothesis = {
    id: detail.id,
    project_id: detail.project_id,
    origin: detail.origin,
    generating_run_id: detail.generating_run_id,
    statement: detail.statement,
    motivation: detail.motivation,
    null_hypothesis: detail.null_hypothesis,
    null_not_applicable_reason: detail.null_not_applicable_reason,
    assumptions: detail.assumptions,
    predicted_observation: detail.predicted_observation,
    coverage_record_id: detail.coverage_record_id,
    counterevidence_searched_at: detail.counterevidence_searched_at,
    feasibility: detail.feasibility,
    basis: detail.basis,
    status: detail.status,
    created_at: detail.created_at,
    created_by: detail.created_by,
    updated_at: detail.updated_at,
    row_version: detail.row_version,
  };
  return { ...summary, ...overrides };
}

/** A claim asserted in the project itself, not read from a paper; claim() is one from a paper. */
export function projectClaim(overrides: Partial<ClaimSummary> = {}): ClaimSummary {
  return claim({
    id: id(31),
    project_id: P,
    paper_version_id: null,
    proposition: "Latent rollouts drift less when trained on longer clips.",
    origin: "human_created",
    review_status: "proposed",
    accepted: false,
    ...overrides,
  });
}

/** The paper version of claim(), as GET paper-versions?ids= names it. */
export function versionSummary(overrides: Partial<PaperVersionSummary> = {}): PaperVersionSummary {
  return {
    id: id(11),
    paper_id: id(10),
    paper_title: "WorldSim: Long-Horizon Video World Models",
    version_label: "v1",
    version_kind: "preprint",
    retraction_status: "none",
    created_at: CREATED,
    ...overrides,
  };
}

/**
 * GET claims as the API answers it for a project: the claims asserted in the project and, with
 * include_papers, the claims of its papers too, paged by limit and offset.
 */
export function claimsInScope(claims: ClaimSummary[]) {
  return ({ url }: FakeRequest): FakeReply => {
    const projectId = url.searchParams.get("project_id");
    const withPapers = url.searchParams.get("include_papers") === "true";
    const inScope = claims.filter(
      (item) =>
        (projectId !== null && item.project_id === projectId) ||
        (withPapers && item.paper_version_id !== null),
    );
    const offset = Number(url.searchParams.get("offset") ?? "0");
    const limit = Number(url.searchParams.get("limit") ?? "50");
    return { body: { items: inScope.slice(offset, offset + limit) } };
  };
}

// ------------------------------------------------------------------ research map (scene)

export function sceneNode(overrides: Partial<GraphSceneNode> = {}): GraphSceneNode {
  return {
    id: id(70),
    kind: "paper",
    node_type: "paper",
    canonical_id: id(10),
    label: "WorldSim: Long-Horizon Video World Models",
    paper_id: id(10),
    year: 2024,
    first_year: 2024,
    venue: "NeurIPS",
    retracted: false,
    degree: 1,
    community_ids: [],
    ...overrides,
  };
}

export function sceneEdge(overrides: Partial<GraphSceneEdge> = {}): GraphSceneEdge {
  return {
    id: id(1080),
    source: id(70),
    target: id(71),
    predicate: "USES_DATASET",
    structural: false,
    weight: 1,
    evidence_count: 1,
    review_statuses: { machine_verified: 1 },
    graph_edge_ids: [id(80)],
    ...overrides,
  };
}

export function sceneCommunity(overrides: Partial<SceneCommunity> = {}): SceneCommunity {
  return {
    id: id(1200),
    level: 0,
    title: "Video world models",
    parent_id: null,
    size: 2,
    ...overrides,
  };
}

export function graphScene(overrides: Partial<GraphScene> = {}): GraphScene {
  const nodes = overrides.nodes ?? [];
  const edges = overrides.edges ?? [];
  return {
    projection_version: 3,
    built_at: CREATED,
    granularity: "research",
    focus_node_id: null,
    nodes,
    edges,
    communities: [],
    community_index_version: null,
    community_index_stale: false,
    truncated: false,
    total_nodes: nodes.length,
    total_edges: edges.length,
    ...overrides,
  };
}

export function evidenceQuote(overrides: Partial<EvidenceQuote> = {}): EvidenceQuote {
  return {
    span_id: id(60),
    paper_version_id: id(20),
    page_start: 6,
    page_end: 6,
    span_kind: "text",
    text: "We train on the CityDrive dataset for 400k steps.",
    truncated: false,
    ...overrides,
  };
}

export function edgeEvidence(overrides: Partial<GraphEdgeEvidence> = {}): GraphEdgeEvidence {
  return {
    edge: edge(),
    source: node(),
    target: node({
      id: id(71),
      node_type: "entity",
      canonical_id: id(31),
      label: "CityDrive",
      paper_id: null,
    }),
    quotes: [evidenceQuote()],
    ...overrides,
  };
}

export function semanticLayout(overrides: Partial<SemanticLayout> = {}): SemanticLayout {
  return {
    embedder: "hashing-v1",
    basis: "lexical",
    explained_variance: [0.21, 0.12, 0.08],
    papers_total: 1,
    points: [{ paper_id: id(10), x: 0.1, y: -0.2, z: 0.3 }],
    skipped: null,
    ...overrides,
  };
}
