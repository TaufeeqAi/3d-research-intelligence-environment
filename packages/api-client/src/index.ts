import createClient, { type Client } from "openapi-fetch";

import type { components, paths } from "./generated/schema";

export type { components, paths };
export type ApiClient = Client<paths>;

export type HealthResponse = components["schemas"]["HealthResponse"];
export type ReadinessResponse = components["schemas"]["ReadinessResponse"];

type Schemas = components["schemas"];
export type Problem = Schemas["Problem"];
// What a client reads before it signs in (ADR-029).
export type ServerMeta = Schemas["ServerMeta"];
export type SignInMethod = ServerMeta["sign_in"];
export type OidcSignIn = Schemas["OidcSignIn"];
export type DevelopmentSignIn = Schemas["DevelopmentSignIn"];
export type Me = Schemas["Me"];
export type Workspace = Schemas["Workspace"];
export type WorkspaceOverview = Schemas["WorkspaceOverview"];
export type Deletion = Schemas["Deletion"];
export type DeletionPreview = Schemas["DeletionPreview"];
export type DataExport = Schemas["Export"];
// API tokens and sessions (ADR-035).
export type ApiToken = Schemas["ApiToken"];
export type ApiTokenList = Schemas["ApiTokenList"];
export type NewApiToken = Schemas["NewApiToken"];
export type OrganizationApiTokens = Schemas["OrganizationApiTokens"];
export type OrganizationMember = Schemas["OrganizationMember"];
export type ModelProvider = Schemas["ModelProvider"];
export type ProviderCredential = Schemas["ProviderCredential"];
export type CredentialCreate = Schemas["CredentialCreate"];
export type CredentialUpdate = Schemas["CredentialUpdate"];
export type CheckedCredential = Schemas["CheckedCredential"];
export type ModelOption = Schemas["ModelOption"];
export type TaskChoice = Schemas["TaskChoice"];
export type TaskChoiceIn = Schemas["TaskChoiceIn"];
export type TaskSetting = Schemas["TaskSetting"];
export type WorkspaceAiSettings = Schemas["WorkspaceAiSettings"];
export type Project = Schemas["Project"];
export type Paper = Schemas["Paper"];
export type PaperVersion = Schemas["PaperVersion"];
export type ParseRun = Schemas["ParseRun"];
export type EvidenceSpan = Schemas["EvidenceSpan"];
export type Claim = Schemas["Claim"];
export type ClaimSummary = Schemas["ClaimSummary"];
export type ClaimEvidence = Schemas["ClaimEvidence"];
export type IngestionJob = Schemas["IngestionJob"];
export type Upload = Schemas["Upload"];
export type DocumentStructure = Schemas["DocumentStructure"];
export type SpanResolution = Schemas["SpanResolution"];
export type ExtractionRun = Schemas["ExtractionRun"];
export type ResearchQuestion = Schemas["ResearchQuestion"];
export type Result = Schemas["Result"];
export type Entity = Schemas["Entity"];
export type SearchRequest = Schemas["SearchRequest"];
export type SearchResponse = Schemas["SearchResponse"];
export type SearchHit = Schemas["SearchHit"];
export type AskRequest = Schemas["AskRequest"];
export type ResearchRun = Schemas["ResearchRun"];
export type Answer = Schemas["Answer"];
export type AnswerStatement = Schemas["AnswerStatement"];
export type AnswerCitation = Schemas["AnswerCitation"];
export type UnsupportedStatement = Schemas["UnsupportedStatement"];
export type SearchIndexStatus = Schemas["SearchIndexStatus"];
export type GraphLeads = Schemas["GraphLeads"];
export type GraphStatus = Schemas["GraphStatus"];
export type GraphNode = Schemas["GraphNode"];
export type GraphEdge = Schemas["GraphEdge"];
export type Subgraph = Schemas["Subgraph"];
export type GraphPath = Schemas["GraphPath"];
// The research map (ADR-028). Scene node and edge are prefixed so they do not clash with the
// drawing types of @research/scene.
export type GraphScene = Schemas["GraphScene"];
export type GraphSceneNode = Schemas["SceneNode"];
export type GraphSceneEdge = Schemas["SceneEdge"];
export type SceneCommunity = Schemas["SceneCommunity"];
export type SceneGranularity = Schemas["SceneGranularity"];
export type GraphEdgeEvidence = Schemas["GraphEdgeEvidence"];
export type GraphEdgeEvidenceList = Schemas["GraphEdgeEvidenceList"];
export type EvidenceQuote = Schemas["EvidenceQuote"];
export type SemanticLayout = Schemas["SemanticLayout"];
export type SemanticPoint = Schemas["SemanticPoint"];
export type Relationship = Schemas["Relationship"];
export type Citation = Schemas["Citation"];
export type EntityPaper = Schemas["EntityPaper"];
export type MergeCandidate = Schemas["MergeCandidate"];
export type EntityMergeEvent = Schemas["EntityMergeEvent"];
export type EntityHistory = Schemas["EntityHistory"];
export type RoleAssignment = Schemas["RoleAssignment"];
export type Permission = RoleAssignment["permissions"][number];
export type PaperVersionSummary = Schemas["PaperVersionSummary"];
export type EvidenceLink = Schemas["EvidenceLink"];
export type Experiment = Schemas["Experiment"];
export type Condition = Schemas["Condition"];
export type EntityRef = Schemas["EntityRef"];
export type DocumentSection = Schemas["DocumentSection"];
export type BoundingBox = Schemas["BoundingBox"];
export type ClaimReview = Schemas["ClaimReview"];
export type ReviewStatus = Schemas["ReviewStatus"];
export type IngestionState = Schemas["IngestionState"];
export type RetrievalMode = Schemas["RetrievalMode"];
export type AnswerCoverage = Schemas["AnswerCoverage"];
export type ProjectResultTable = Schemas["ProjectResultTable"];
export type ProjectResult = Schemas["ProjectResult"];
export type Comparability = Schemas["Comparability"];
export type MetricUsage = Schemas["MetricUsage"];
export type RetrievalPath = Schemas["RetrievalPath"];
export type Routing = Schemas["Routing"];
export type StructuredResults = Schemas["StructuredResults"];
export type ResultComparison = Schemas["ResultComparison"];
export type ComparedResult = Schemas["ComparedResult"];
export type ResultCondition = Schemas["ResultCondition"];
export type CommunityLeads = Schemas["CommunityLeads"];
export type ConsultedCommunity = Schemas["ConsultedCommunity"];
export type AnswerCommunity = Schemas["AnswerCommunity"];
export type GraphRagStatus = Schemas["GraphRagStatus"];
export type GraphRagBuild = Schemas["GraphRagBuild"];
export type Community = Schemas["Community"];
export type CommunityDetail = Schemas["CommunityDetail"];
export type CommunityMember = Schemas["CommunityMember"];
export type CommunityFinding = Schemas["CommunityFinding"];
export type CommunityList = Schemas["CommunityList"];
export type CounterEvidence = Schemas["CounterEvidence"];
export type CounterSearchOutcome = Schemas["CounterSearchOutcome"];
export type CounterFinding = Schemas["CounterFinding"];
export type ConflictType = Schemas["ConflictType"];
export type ConflictStatus = Schemas["ConflictStatus"];
export type ConflictOrigin = Schemas["ConflictOrigin"];
export type ConflictSide = Schemas["ConflictSide"];
export type ConditionRow = Schemas["ConditionRow"];
export type ConditionValue = Schemas["ConditionValue"];
export type AlternativeExplanation = Schemas["AlternativeExplanation"];
export type ConflictEvidence = Schemas["ConflictEvidence"];
export type ConflictAssessment = Schemas["ConflictAssessment"];
export type ConflictAssessmentDetail = Schemas["ConflictAssessmentDetail"];
export type ConflictDiscovery = Schemas["ConflictDiscovery"];
export type GapAnalysis = Schemas["GapAnalysis"];
export type GapAnalysisOutputs = Schemas["GapAnalysisOutputs"];
export type CandidateGap = Schemas["CandidateGap"];
export type GapTextCheck = Schemas["GapTextCheck"];
export type GapScope = Schemas["GapScope"];
export type Hypothesis = Schemas["Hypothesis"];
export type HypothesisDetail = Schemas["HypothesisDetail"];
export type HypothesisStatus = Schemas["HypothesisStatus"];
export type HypothesisEvidence = Schemas["HypothesisEvidence"];
export type HypothesisCreate = Schemas["HypothesisCreate"];
export type HypothesisUpdate = Schemas["HypothesisUpdate"];
export type FalsificationCriterion = Schemas["FalsificationCriterion"];
export type ExperimentProposal = Schemas["ExperimentProposal"];
export type ExperimentBaseline = Schemas["ExperimentBaseline"];
export type ProposalRequest = Schemas["ProposalRequest"];
export type CoverageRecord = Schemas["CoverageRecord"];
export type HumanReview = Schemas["HumanReview"];
export type ReviewDecision = Schemas["ReviewDecision"];
export type EvidenceRole = Schemas["EvidenceRole"];

export interface ApiClientOptions {
  /** Origin of the API, e.g. "http://127.0.0.1:8000". Empty string means same origin. */
  baseUrl: string;
  /** Injected for tests; defaults to the global fetch. */
  fetch?: typeof globalThis.fetch;
  /**
   * Development sign-in only: the subject of a registered user, sent as X-Dev-Subject.
   * The API refuses this header outside local, test and CI environments.
   */
  devSubject?: string;
  /**
   * OIDC sign-in: returns the current access token, sent as a bearer token on every request.
   * Called per request so a token refreshed in the meantime is used; null sends none.
   */
  accessToken?: () => string | null | Promise<string | null>;
}

export const DEV_SUBJECT_HEADER = "X-Dev-Subject";

export function createApiClient({
  baseUrl,
  fetch,
  devSubject,
  accessToken,
}: ApiClientOptions): ApiClient {
  const client = createClient<paths>({
    baseUrl,
    ...(fetch ? { fetch } : {}),
    ...(devSubject ? { headers: { [DEV_SUBJECT_HEADER]: devSubject } } : {}),
  });
  if (accessToken) {
    client.use({
      async onRequest({ request }) {
        const token = await accessToken();
        if (token) request.headers.set("Authorization", `Bearer ${token}`);
        return request;
      },
    });
  }
  return client;
}

/** One server-sent event: its name (``message`` when unnamed) and its data lines joined. */
export interface ServerSentEvent {
  event: string;
  data: string;
}

function parseEventBlock(block: string): ServerSentEvent | null {
  let event = "message";
  const data: string[] = [];
  for (const line of block.split(/\r?\n/)) {
    if (!line || line.startsWith(":")) continue; // comments keep the connection alive
    const colon = line.indexOf(":");
    const field = colon < 0 ? line : line.slice(0, colon);
    const value = colon < 0 ? "" : line.slice(colon + 1).replace(/^ /, "");
    if (field === "event") event = value;
    else if (field === "data") data.push(value);
  }
  return data.length > 0 ? { event, data: data.join("\n") } : null;
}

/** Reads a text/event-stream body (for example a streamed research run) event by event. */
export async function* readServerSentEvents(
  stream: ReadableStream<Uint8Array>,
): AsyncGenerator<ServerSentEvent> {
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
      let end = buffer.indexOf("\n\n");
      while (end >= 0) {
        const parsed = parseEventBlock(buffer.slice(0, end));
        buffer = buffer.slice(end + 2);
        if (parsed) yield parsed;
        end = buffer.indexOf("\n\n");
      }
    }
    const last = parseEventBlock(buffer);
    if (last) yield last;
  } finally {
    reader.releaseLock();
  }
}
