// Apps compile this package from source without its tsconfig; the reference brings the
// declarations of the font URL and of troika along wherever this file goes.
// eslint-disable-next-line @typescript-eslint/triple-slash-reference
/// <reference path="../ambient.d.ts" />
import greekUrl from "@fontsource/inter/files/inter-greek-500-normal.woff?url";
import fontUrl from "@fontsource/inter/files/inter-latin-500-normal.woff?url";
import { configureTextBuilder } from "troika-three-text";

/**
 * Labels are set in Inter, the app's typeface, from files bundled with the app: no request to
 * a font CDN, so labels work offline and under the desktop shell's content security policy.
 * Troika asks a public server for glyphs that neither file has, and no setting turns that off,
 * so every text goes through ./labelText first.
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
  // The "default" font is the one tried after the label's own.
  configureTextBuilder({ useWorker: false, defaultFontURL: greekUrl });
}
