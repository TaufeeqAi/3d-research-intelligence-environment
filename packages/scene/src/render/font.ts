// Apps compile this package from source without its tsconfig; the reference brings the
// declarations of the font URL and of troika along wherever this file goes.
// eslint-disable-next-line @typescript-eslint/triple-slash-reference
/// <reference path="../ambient.d.ts" />
import fontUrl from "@fontsource/inter/files/inter-latin-500-normal.woff?url";
import { configureTextBuilder } from "troika-three-text";

/**
 * Labels are set in Inter, the app's typeface, from a file bundled with the app: no request to
 * a font CDN, so labels work offline and under the desktop shell's content security policy.
 * (Glyphs outside Latin fall back to troika's own resolver, which needs network access.)
 */
export const LABEL_FONT = fontUrl;

let configured = false;

/**
 * Typesetting runs on the main thread. Troika's worker is built from a blob URL, which the
 * desktop shell's policy (worker-src 'self') forbids; a few dozen labels are cheap to set.
 */
export function configureLabels() {
  if (configured) return;
  configured = true;
  configureTextBuilder({ useWorker: false });
}
