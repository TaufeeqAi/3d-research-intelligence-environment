/** URL builders: shareable context lives in the URL (architecture charter, state ownership). */

function query(params: Record<string, string | number | null | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== null && value !== undefined && value !== "") search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

export const paths = {
  home: () => "/",
  signIn: (next?: string) => `/sign-in${query({ next })}`,
  /** Where the identity provider sends the browser back (OIDC sign-in, ADR-029). */
  authCallback: () => "/auth/callback",
  system: () => "/system",
  workspace: (w: string) => `/w/${w}`,
  overview: (w: string) => `/w/${w}/overview`,
  library: (w: string) => `/w/${w}/library`,
  ingestion: (w: string) => `/w/${w}/ingestion`,
  paper: (w: string, paper: string, params: { version?: string; tab?: string } = {}) =>
    `/w/${w}/papers/${paper}${query(params)}`,
  reader: (
    w: string,
    version: string,
    params: { span?: string; claim?: string; page?: number } = {},
  ) => `/w/${w}/read/${version}${query(params)}`,
  /** Opens the reader at a span whose paper version the caller does not know. */
  evidence: (w: string, span: string) => `/w/${w}/evidence/${span}`,
  review: (w: string) => `/w/${w}/review`,
  entities: (w: string, params: { type?: string; q?: string } = {}) =>
    `/w/${w}/entities${query(params)}`,
  entity: (w: string, entity: string) => `/w/${w}/entities/${entity}`,
  /** The research map; the full set of its URL parameters is in features/map/urlState.ts. */
  map: (w: string, params: { view?: string; node?: string; focus?: string } = {}) =>
    `/w/${w}/map${query(params)}`,
  explore: (w: string, params: { node?: string; target?: string } = {}) =>
    `/w/${w}/explore${query(params)}`,
  themes: (w: string, params: { level?: number; q?: string } = {}) =>
    `/w/${w}/themes${query(params)}`,
  theme: (w: string, community: string) => `/w/${w}/themes/${community}`,
  projects: (w: string) => `/w/${w}/projects`,
  project: (w: string, project: string, section = "") =>
    `/w/${w}/projects/${project}${section ? `/${section}` : ""}`,
  run: (w: string, project: string, run: string) => `/w/${w}/projects/${project}/runs/${run}`,
  conflicts: (
    w: string,
    project: string,
    params: { status?: string; type?: string; origin?: string } = {},
  ) => `/w/${w}/projects/${project}/conflicts${query(params)}`,
  conflict: (w: string, project: string, assessment: string) =>
    `/w/${w}/projects/${project}/conflicts/${assessment}`,
  gaps: (w: string, project: string) => `/w/${w}/projects/${project}/gaps`,
  gapAnalysis: (w: string, project: string, run: string) =>
    `/w/${w}/projects/${project}/gaps/${run}`,
  hypotheses: (w: string, project: string, params: { status?: string } = {}) =>
    `/w/${w}/projects/${project}/hypotheses${query(params)}`,
  hypothesis: (w: string, project: string, hypothesis: string) =>
    `/w/${w}/projects/${project}/hypotheses/${hypothesis}`,
  aiSettings: (w: string) => `/w/${w}/settings/ai`,
  /** API tokens and sessions: the person's own, and the organization's for administrators. */
  access: (w: string) => `/w/${w}/access`,
  /** Export and deletion of the workspace; a project has a section "data" of its own. */
  workspaceData: (w: string) => `/w/${w}/data`,
};
