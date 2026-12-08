import type { SceneNode, SceneNodeKind, Vec3 } from "./types";

const KIND_HEIGHT: Record<SceneNodeKind, number> = {
  paper: 0,
  method: 1.5,
  dataset: -1.5,
  metric: -3,
};

/**
 * Deterministic placeholder layout: nodes on a ring, one height band per node kind.
 * Force, cluster, semantic and timeline layouts (computed in a worker) replace it in M9.
 */
export function ringLayout(nodes: readonly SceneNode[], radius = 4): Map<string, Vec3> {
  const positions = new Map<string, Vec3>();
  const count = nodes.length;
  nodes.forEach((node, index) => {
    const angle = count === 0 ? 0 : (2 * Math.PI * index) / count;
    positions.set(node.id, [
      round(radius * Math.cos(angle)),
      KIND_HEIGHT[node.kind],
      round(radius * Math.sin(angle)),
    ]);
  });
  return positions;
}

function round(value: number): number {
  return Math.round(value * 1e6) / 1e6;
}
