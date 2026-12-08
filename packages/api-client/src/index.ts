import createClient, { type Client } from "openapi-fetch";

import type { components, paths } from "./generated/schema";

export type { components, paths };
export type ApiClient = Client<paths>;

export type HealthResponse = components["schemas"]["HealthResponse"];
export type ReadinessResponse = components["schemas"]["ReadinessResponse"];

type Schemas = components["schemas"];
export type Problem = Schemas["Problem"];
export type Me = Schemas["Me"];
export type Workspace = Schemas["Workspace"];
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
export type Relationship = Schemas["Relationship"];
export type Citation = Schemas["Citation"];
export type EntityPaper = Schemas["EntityPaper"];
export type MergeCandidate = Schemas["MergeCandidate"];
export type EntityMergeEvent = Schemas["EntityMergeEvent"];
export type EntityHistory = Schemas["EntityHistory"];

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
}

export const DEV_SUBJECT_HEADER = "X-Dev-Subject";

export function createApiClient({ baseUrl, fetch, devSubject }: ApiClientOptions): ApiClient {
  return createClient<paths>({
    baseUrl,
    ...(fetch ? { fetch } : {}),
    ...(devSubject ? { headers: { [DEV_SUBJECT_HEADER]: devSubject } } : {}),
  });
}
