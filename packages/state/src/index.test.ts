import { describe, expect, it } from "vitest";

import { createExplorerUiStore } from "./index";

describe("explorer UI store", () => {
  it("starts with nothing selected and the scene preview closed", () => {
    const state = createExplorerUiStore().getState();

    expect(state.selectedNodeId).toBeNull();
    expect(state.scenePreviewOpen).toBe(false);
  });

  it("selects and clears a node", () => {
    const store = createExplorerUiStore();

    store.getState().selectNode("paper:1");
    expect(store.getState().selectedNodeId).toBe("paper:1");

    store.getState().selectNode(null);
    expect(store.getState().selectedNodeId).toBeNull();
  });

  it("toggles the scene preview", () => {
    const store = createExplorerUiStore();

    store.getState().toggleScenePreview();
    expect(store.getState().scenePreviewOpen).toBe(true);
    store.getState().toggleScenePreview();
    expect(store.getState().scenePreviewOpen).toBe(false);
  });
});
