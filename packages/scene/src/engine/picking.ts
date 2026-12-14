import type { Matrix4 } from "three";

import type { SceneModel } from "./model";
import type { SceneRuntime } from "./runtime";

export interface Viewport {
  width: number;
  height: number;
}

/** Extra reach around a node, in CSS pixels: targets bigger than the marks they stand for. */
export const NODE_TOLERANCE = 6;
/** Distance from an edge, in CSS pixels, within which a click picks it. */
export const EDGE_TOLERANCE = 6;

/** Projects a world point to CSS pixels; `w` is clip-space depth (<= 0 is behind the camera). */
function project(
  e: ArrayLike<number>,
  x: number,
  y: number,
  z: number,
  viewport: Viewport,
): [number, number, number] {
  const cx = e[0]! * x + e[4]! * y + e[8]! * z + e[12]!;
  const cy = e[1]! * x + e[5]! * y + e[9]! * z + e[13]!;
  const cw = e[3]! * x + e[7]! * y + e[11]! * z + e[15]!;
  if (cw <= 1e-6) return [NaN, NaN, cw];
  return [((cx / cw + 1) / 2) * viewport.width, ((1 - cy / cw) / 2) * viewport.height, cw];
}

/**
 * The node under the pointer, picked in screen space against the drawn size of each node plus
 * a tolerance, so small or distant nodes can still be hit. Among overlapping candidates the
 * one closest to the pointer wins, then the one nearest the camera. Hidden nodes are skipped.
 *
 * @param viewProjection camera projection x view matrix
 * @param projectionScale vertical focal factor (projectionMatrix.elements[5])
 */
export function pickNode(
  model: SceneModel,
  runtime: SceneRuntime,
  viewProjection: Matrix4,
  projectionScale: number,
  viewport: Viewport,
  pointerX: number,
  pointerY: number,
): number {
  const e = viewProjection.elements;
  const { positions } = runtime;
  let best = -1;
  let bestScore = Infinity;
  let bestDepth = Infinity;
  for (let i = 0; i < model.nodeCount; i += 1) {
    if (runtime.nodeVisible[i]! < 0.5) continue;
    const [sx, sy, w] = project(
      e,
      positions[i * 3]!,
      positions[i * 3 + 1]!,
      positions[i * 3 + 2]!,
      viewport,
    );
    if (!(w > 0)) continue;
    const radius = (model.radii[i]! * projectionScale * viewport.height) / (2 * w);
    const distance = Math.hypot(sx - pointerX, sy - pointerY);
    if (distance > radius + NODE_TOLERANCE) continue;
    const score = Math.max(0, distance - radius);
    if (score < bestScore - 0.5 || (Math.abs(score - bestScore) <= 0.5 && w < bestDepth)) {
      best = i;
      bestScore = score;
      bestDepth = w;
    }
  }
  return best;
}

/** The visible edge nearest the pointer within the tolerance, or -1. */
export function pickEdge(
  model: SceneModel,
  runtime: SceneRuntime,
  viewProjection: Matrix4,
  viewport: Viewport,
  pointerX: number,
  pointerY: number,
): number {
  const e = viewProjection.elements;
  const { positions } = runtime;
  let best = -1;
  let bestDistance = EDGE_TOLERANCE;
  for (let k = 0; k < model.edgeCount; k += 1) {
    // Dimmed edges stay pickable: the user can see them, faintly.
    if (runtime.edgeVisible[k]! < 0.5) continue;
    const s = model.edgeSource[k]! * 3;
    const t = model.edgeTarget[k]! * 3;
    const [ax, ay, aw] = project(e, positions[s]!, positions[s + 1]!, positions[s + 2]!, viewport);
    const [bx, by, bw] = project(e, positions[t]!, positions[t + 1]!, positions[t + 2]!, viewport);
    if (!(aw > 0) || !(bw > 0)) continue;
    const dx = bx - ax;
    const dy = by - ay;
    const lengthSquared = dx * dx + dy * dy;
    const u =
      lengthSquared < 1e-9
        ? 0
        : Math.min(1, Math.max(0, ((pointerX - ax) * dx + (pointerY - ay) * dy) / lengthSquared));
    const distance = Math.hypot(ax + u * dx - pointerX, ay + u * dy - pointerY);
    if (distance < bestDistance) {
      best = k;
      bestDistance = distance;
    }
  }
  return best;
}
