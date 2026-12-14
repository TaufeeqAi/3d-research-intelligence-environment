import type { SceneNodeKind } from "@research/scene";
import { useExplorerUi } from "@research/state";
import { Badge, Button, cn, Panel, Spinner } from "@research/ui";
import { Box, EyeOff } from "lucide-react";
import { lazy, Suspense } from "react";

import { sampleGraph } from "../fixtures/sampleGraph";

// Three.js is large; load the 3D view only when it is opened.
const ScenePreview = lazy(() => import("./ScenePreview"));

const KIND_TONE: Record<SceneNodeKind, "accent" | "info" | "success" | "warning"> = {
  paper: "accent",
  method: "info",
  dataset: "success",
  metric: "warning",
};

/**
 * The list is the primary, accessible view. The 3D view is optional and shows the same
 * selection: it is never the only way to reach information (architecture charter §2).
 */
export function ExplorerPreview() {
  const selectedNodeId = useExplorerUi((state) => state.selectedNodeId);
  const selectNode = useExplorerUi((state) => state.selectNode);
  const scenePreviewOpen = useExplorerUi((state) => state.scenePreviewOpen);
  const toggleScenePreview = useExplorerUi((state) => state.toggleScenePreview);

  return (
    <Panel
      title="Explorer preview"
      description="Sample data only, to exercise the list and 3D views. Not extracted from papers."
      actions={
        <Button size="sm" onClick={toggleScenePreview} aria-pressed={scenePreviewOpen}>
          {scenePreviewOpen ? <EyeOff /> : <Box />}
          {scenePreviewOpen ? "Hide 3D view" : "Show 3D view"}
        </Button>
      }
    >
      <div className="grid gap-4 md:grid-cols-[minmax(12rem,17rem)_minmax(0,1fr)]">
        <ul
          className="m-0 grid list-none content-start gap-1.5 p-0"
          aria-label="Sample graph nodes"
        >
          {sampleGraph.nodes.map((node) => {
            const selected = node.id === selectedNodeId;
            return (
              <li key={node.id}>
                <button
                  type="button"
                  aria-pressed={selected}
                  onClick={() => selectNode(selected ? null : node.id)}
                  className={cn(
                    "flex w-full items-center gap-2.5 rounded-lg border px-3 py-2 text-left text-[0.8125rem] transition-colors",
                    selected
                      ? "border-accent bg-accent-soft text-accent-soft-fg"
                      : "border-border bg-surface text-fg hover:border-border-strong hover:bg-surface-2",
                  )}
                >
                  <Badge tone={KIND_TONE[node.kind]} className="w-16 justify-center capitalize">
                    {node.kind}
                  </Badge>
                  <span className="min-w-0 truncate font-medium">{node.label}</span>
                </button>
              </li>
            );
          })}
        </ul>
        {scenePreviewOpen ? (
          <div className="min-h-90 overflow-hidden rounded-xl border border-border bg-surface-2">
            <Suspense
              fallback={
                <p className="m-0 flex h-full min-h-90 items-center justify-center gap-2 text-[0.8125rem] text-fg-muted">
                  <Spinner />
                  Loading 3D view…
                </p>
              }
            >
              <ScenePreview
                graph={sampleGraph}
                selectedNodeId={selectedNodeId}
                onSelectNode={selectNode}
              />
            </Suspense>
          </div>
        ) : (
          <div className="flex min-h-40 flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-border bg-surface-2 p-6 text-center">
            <Box aria-hidden="true" className="size-6 text-fg-subtle" />
            <p className="m-0 max-w-sm text-[0.8125rem] text-fg-muted">
              The list is the full view. Open the 3D view to see the same nodes in space; the
              selection is shared.
            </p>
          </div>
        )}
      </div>
    </Panel>
  );
}
