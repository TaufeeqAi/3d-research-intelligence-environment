/** Font files imported as URLs (resolved by the bundler: Vite in the app and in Vitest). */
declare module "*.woff?url" {
  const url: string;
  export default url;
}

/** The same files as data URLs, for the test that reads which glyphs they have. */
declare module "*.woff?inline" {
  const url: string;
  export default url;
}

/**
 * troika-three-text ships declarations but does not point to them from its package.json, so
 * the one function the scene calls is declared here.
 */
declare module "troika-three-text" {
  export function configureTextBuilder(config: {
    useWorker?: boolean;
    sdfGlyphSize?: number;
    defaultFontURL?: string | null;
    unicodeFontsURL?: string | null;
  }): void;
}
