import { ResearchScene, type SceneGraph } from "@research/scene";

interface ScenePreviewProps {
  graph: SceneGraph;
  selectedNodeId: string | null;
  onSelectNode: (id: string | null) => void;
}

export default function ScenePreview({ graph, selectedNodeId, onSelectNode }: ScenePreviewProps) {
  return (
    <ResearchScene
      graph={graph}
      selectedNodeId={selectedNodeId}
      onSelectNode={onSelectNode}
      ariaLabel={`3D view of ${graph.nodes.length} sample nodes. The list beside it shows the same nodes.`}
    />
  );
}
