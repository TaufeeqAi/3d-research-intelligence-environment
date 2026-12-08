import { createStore, useStore } from "zustand";

/**
 * Transient interaction state shared between views (for example the list view and the 3D view
 * agree on which node is selected). Scientific records never live here: they come from the API
 * through TanStack Query, and shareable context belongs in the URL.
 */
export interface ExplorerUiState {
  selectedNodeId: string | null;
  scenePreviewOpen: boolean;
  selectNode: (id: string | null) => void;
  toggleScenePreview: () => void;
}

export function createExplorerUiStore() {
  return createStore<ExplorerUiState>()((set) => ({
    selectedNodeId: null,
    scenePreviewOpen: false,
    selectNode: (id) => set({ selectedNodeId: id }),
    toggleScenePreview: () => set((state) => ({ scenePreviewOpen: !state.scenePreviewOpen })),
  }));
}

export type ExplorerUiStore = ReturnType<typeof createExplorerUiStore>;

export const explorerUiStore: ExplorerUiStore = createExplorerUiStore();

export function useExplorerUi<T>(selector: (state: ExplorerUiState) => T): T {
  return useStore(explorerUiStore, selector);
}
