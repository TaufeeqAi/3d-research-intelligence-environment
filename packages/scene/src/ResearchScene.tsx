import { Canvas, type ThreeEvent } from "@react-three/fiber";
import { useMemo } from "react";

import { ringLayout } from "./layout";
import type { SceneGraph, SceneNodeKind } from "./types";

const KIND_COLOR: Record<SceneNodeKind, string> = {
  paper: "#4f8cff",
  method: "#f2a93b",
  dataset: "#3ec28f",
  metric: "#c678dd",
};

export interface ResearchSceneProps {
  graph: SceneGraph;
  selectedNodeId: string | null;
  onSelectNode: (id: string | null) => void;
  /** Accessible description of what the canvas shows; the canvas itself is not readable. */
  ariaLabel: string;
}

/**
 * Renders a graph DTO and reports selection. It holds no scientific state of its own:
 * selection is owned by the caller, and every node ID refers to a canonical record.
 */
export function ResearchScene({
  graph,
  selectedNodeId,
  onSelectNode,
  ariaLabel,
}: ResearchSceneProps) {
  const positions = useMemo(() => ringLayout(graph.nodes), [graph.nodes]);

  const edgePositions = useMemo(() => {
    const coordinates: number[] = [];
    for (const edge of graph.edges) {
      const from = positions.get(edge.source);
      const to = positions.get(edge.target);
      if (from && to) coordinates.push(...from, ...to);
    }
    return new Float32Array(coordinates);
  }, [graph.edges, positions]);

  return (
    <Canvas
      role="img"
      aria-label={ariaLabel}
      camera={{ position: [0, 4, 10], fov: 50 }}
      onPointerMissed={() => onSelectNode(null)}
    >
      <ambientLight intensity={0.6} />
      <directionalLight position={[5, 10, 5]} intensity={0.8} />

      <lineSegments>
        <bufferGeometry>
          <bufferAttribute attach="attributes-position" args={[edgePositions, 3]} />
        </bufferGeometry>
        <lineBasicMaterial color="#8a93a6" />
      </lineSegments>

      {graph.nodes.map((node) => {
        const position = positions.get(node.id);
        if (!position) return null;
        const selected = node.id === selectedNodeId;
        return (
          <mesh
            key={node.id}
            position={position}
            scale={selected ? 1.6 : 1}
            onClick={(event: ThreeEvent<MouseEvent>) => {
              event.stopPropagation();
              onSelectNode(node.id);
            }}
          >
            <sphereGeometry args={[0.3, 24, 24]} />
            <meshStandardMaterial
              color={KIND_COLOR[node.kind]}
              emissive={selected ? "#ffffff" : "#000000"}
              emissiveIntensity={selected ? 0.35 : 0}
            />
          </mesh>
        );
      })}
    </Canvas>
  );
}
