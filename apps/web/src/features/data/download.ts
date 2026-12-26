import type { ApiClient, DataExport } from "@research/api-client";

import { ApiError, retryAfterOf } from "../../lib/api";
import { downloadBlob } from "../../lib/export";

interface SaveTarget {
  createWritable(): Promise<WritableStream<Uint8Array>>;
}

type SavePicker = (options: {
  suggestedName: string;
  types: { description: string; accept: Record<string, string[]> }[];
}) => Promise<SaveTarget>;

/** The browser's "save as" dialog, where it exists (Chromium). */
function savePicker(): SavePicker | null {
  const picker = (window as { showSaveFilePicker?: SavePicker }).showSaveFilePicker;
  return typeof picker === "function" ? picker.bind(window) : null;
}

/** The name the server gives the file too. The end of an identifier is what tells two apart. */
export function exportFileName(item: DataExport): string {
  return `research-export-${item.created_at.slice(0, 10)}-${item.id.slice(-8)}.zip`;
}

async function content(api: ApiClient, item: DataExport): Promise<Response> {
  const { response, error } = await api.GET(
    "/api/v1/workspaces/{workspace_id}/exports/{export_id}/content",
    {
      params: { path: { workspace_id: item.workspace_id, export_id: item.id } },
      parseAs: "stream",
    },
  );
  if (!response.ok) {
    throw new ApiError(
      response.status,
      error && typeof error === "object" && "detail" in error ? error : null,
      retryAfterOf(response),
    );
  }
  return response;
}

export type Saved = "saved" | "downloaded" | "cancelled";

/**
 * Saves an export to the person's computer. The request needs the session, so a plain link
 * would not do. Where the browser can write to a file, the archive goes straight to disk,
 * however large it is. Elsewhere, also in the desktop app, the page collects it first and then
 * downloads it like every other export of this app.
 */
export async function saveExport(
  api: ApiClient,
  item: DataExport,
  { desktop }: { desktop: boolean },
): Promise<Saved> {
  const name = exportFileName(item);
  const pick = desktop ? null : savePicker();
  if (pick) {
    let file: SaveTarget;
    try {
      // First of all: browsers show the dialog only right after a click.
      file = await pick({
        suggestedName: name,
        types: [{ description: "ZIP archive", accept: { "application/zip": [".zip"] } }],
      });
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") return "cancelled";
      throw error;
    }
    const response = await content(api, item);
    if (!response.body) throw new TypeError("The server sent an empty answer.");
    await response.body.pipeTo(await file.createWritable());
    return "saved";
  }
  const response = await content(api, item);
  downloadBlob(name, new Blob([await response.arrayBuffer()], { type: "application/zip" }));
  return "downloaded";
}
