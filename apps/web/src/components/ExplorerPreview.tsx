import { useExplorerUi } from "@research/state";
import { Panel } from "@research/ui";
import { lazy, Suspense } from "react";

import { sampleGraph } from "../fixtures/sampleGraph";

// Three.js is large; load the 3D view only when it is opened.
const ScenePreview = lazy(() => import("./ScenePreview"));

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
        <button type="button" onClick={toggleScenePreview} aria-pressed={scenePreviewOpen}>
          {scenePreviewOpen ? "Hide 3D view" : "Show 3D view"}
        </button>
      }
    >
      <div className="explorer">
        <ul className="node-list" aria-label="Sample graph nodes">
          {sampleGraph.nodes.map((node) => (
            <li key={node.id}>
              <button
                type="button"
                className="node-list__item"
                aria-pressed={node.id === selectedNodeId}
                onClick={() => selectNode(node.id === selectedNodeId ? null : node.id)}
              >
                <span className={`kind kind--${node.kind}`}>{node.kind}</span> {node.label}
              </button>
            </li>
          ))}
        </ul>
        {scenePreviewOpen ? (
          <div className="scene-frame">
            <Suspense fallback={<p>Loading 3D view…</p>}>
              <ScenePreview
                graph={sampleGraph}
                selectedNodeId={selectedNodeId}
                onSelectNode={selectNode}
              />
            </Suspense>
          </div>
        ) : null}
      </div>
    </Panel>
  );
}
