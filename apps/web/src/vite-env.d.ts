/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** API origin. Empty or unset means same origin (proxied by Vite in development). */
  readonly VITE_API_BASE_URL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
