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
  system: () => "/system",
  workspace: (w: string) => `/w/${w}`,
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
  explore: (w: string, params: { node?: string; target?: string } = {}) =>
    `/w/${w}/explore${query(params)}`,
  themes: (w: string, params: { level?: number; q?: string } = {}) =>
    `/w/${w}/themes${query(params)}`,
  theme: (w: string, community: string) => `/w/${w}/themes/${community}`,
  projects: (w: string) => `/w/${w}/projects`,
  project: (w: string, project: string, section = "") =>
    `/w/${w}/projects/${project}${section ? `/${section}` : ""}`,
  run: (w: string, project: string, run: string) => `/w/${w}/projects/${project}/runs/${run}`,
};
