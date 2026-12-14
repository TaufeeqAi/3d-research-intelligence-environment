import type { Vec3 } from "../types";

/**
 * A line the scene draws to explain a layout: a ring (year of the timeline, hop shell of the
 * relations view), the axis of the timeline, or the floor grid. Guides are recessive by design.
 */
export type LayoutGuide =
  | {
      type: "ring";
      center: Vec3;
      radius: number;
      /** The axis the ring goes around: "y" lies flat, "x" stands across the timeline. */
      axis: "x" | "y" | "z";
      label?: string;
      /** Emphasised rings (every tenth year) are drawn a little brighter. */
      strong?: boolean;
    }
  | { type: "axis"; from: Vec3; to: Vec3; label?: string; strong?: boolean }
  | { type: "floor"; y: number; size: number };

export interface LayoutResult {
  /** x, y, z of each node, in the order of the layout graph. */
  positions: Float32Array;
  guides: LayoutGuide[];
  /** Radius of a sphere around the origin that holds every node. */
  radius: number;
  /**
   * Radius the camera frames: the bulk of the nodes. A few far outliers should not push the
   * whole map into the distance.
   */
  framing: number;
  /**
   * For a long, thin layout lying along the x axis (the timeline): the radius across that axis.
   * `framing` is then the half length, and the camera fits the two separately.
   */
  breadth?: number;
}

export interface LayoutOptions {
  /** 2 lays every node on the y = 0 plane. */
  dimensions?: 2 | 3;
  seed?: number;
  /** Relations layout: the node at the centre. */
  focusId?: string | null;
  /** Semantic layout: given positions, any scale. */
  anchors?: ReadonlyMap<string, Vec3> | null;
  /** Galaxy layout: simulation steps; the default depends on the graph size. */
  iterations?: number;
}

export const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));

/** The i-th of `count` points spread evenly over a unit sphere (Fibonacci lattice). */
export function fibonacciDirection(i: number, count: number): Vec3 {
  if (count <= 1) return [0, 0, 1];
  const y = 1 - (2 * (i + 0.5)) / count;
  const r = Math.sqrt(Math.max(0, 1 - y * y));
  const theta = GOLDEN_ANGLE * i;
  return [Math.cos(theta) * r, y, Math.sin(theta) * r];
}

/** The i-th of `count` points spread evenly over a unit disc (sunflower spiral). */
export function sunflowerPoint(i: number, count: number): readonly [number, number] {
  if (count <= 1) return [0, 0];
  const r = Math.sqrt((i + 0.5) / count);
  const theta = GOLDEN_ANGLE * i;
  return [Math.cos(theta) * r, Math.sin(theta) * r];
}

/** Distance from the origin of the farthest node. */
export function boundingRadius(positions: Float32Array): number {
  let max = 0;
  for (let i = 0; i < positions.length; i += 3) {
    const d = Math.hypot(positions[i]!, positions[i + 1]!, positions[i + 2]!);
    if (d > max) max = d;
  }
  return max;
}

/** Distance from the origin within which `share` of the nodes lie, with a little margin. */
export function framingRadius(positions: Float32Array, share = 0.95): number {
  const count = positions.length / 3;
  if (count === 0) return 0;
  const distances = new Float64Array(count);
  for (let i = 0; i < count; i += 1) {
    distances[i] = Math.hypot(positions[i * 3]!, positions[i * 3 + 1]!, positions[i * 3 + 2]!);
  }
  distances.sort();
  const rank = count < 20 ? count - 1 : Math.floor(share * (count - 1));
  return distances[rank]! * 1.08;
}

/**
 * Moves the centroid to the origin and scales so that the given share of nodes lies within
 * `radius`. Scaling by a percentile rather than the maximum keeps one far outlier from
 * shrinking everything else into a dot.
 */
export function normalisePositions(positions: Float32Array, radius: number, percentile = 0.98) {
  const count = positions.length / 3;
  if (count === 0) return;
  let cx = 0;
  let cy = 0;
  let cz = 0;
  for (let i = 0; i < positions.length; i += 3) {
    cx += positions[i]!;
    cy += positions[i + 1]!;
    cz += positions[i + 2]!;
  }
  cx /= count;
  cy /= count;
  cz /= count;
  const distances = new Float64Array(count);
  for (let i = 0; i < count; i += 1) {
    positions[i * 3] = positions[i * 3]! - cx;
    positions[i * 3 + 1] = positions[i * 3 + 1]! - cy;
    positions[i * 3 + 2] = positions[i * 3 + 2]! - cz;
    distances[i] = Math.hypot(positions[i * 3]!, positions[i * 3 + 1]!, positions[i * 3 + 2]!);
  }
  distances.sort();
  // With few nodes a percentile is just one of them; use the farthest instead.
  const rank = count < 20 ? count - 1 : Math.floor(percentile * (count - 1));
  const reference = distances[Math.min(count - 1, rank)]!;
  if (reference <= 1e-9) return;
  const scale = radius / reference;
  for (let i = 0; i < positions.length; i += 1) positions[i] = positions[i]! * scale;
}

/** Lays every node on the y = 0 plane by moving y into z (used by layouts computed in 2D). */
export function planeFromXY(positions: Float32Array) {
  for (let i = 0; i < positions.length; i += 3) {
    positions[i + 2] = positions[i + 1]!;
    positions[i + 1] = 0;
  }
}

/** Replaces any non-finite coordinate with 0, so one bad input cannot break the whole scene. */
export function sanitise(positions: Float32Array) {
  for (let i = 0; i < positions.length; i += 1) {
    if (!Number.isFinite(positions[i]!)) positions[i] = 0;
  }
}

/**
 * A comfortable overall size for a graph of `count` nodes, in world units. Nodes fill a volume
 * in 3D but only an area in 2D, so a flat map has to spread wider for the same spacing.
 */
export function targetRadius(count: number, dimensions: 2 | 3 = 3): number {
  const n = Math.max(1, count);
  return dimensions === 3 ? 14 + 4.2 * Math.cbrt(n) : 10 + 2.3 * Math.sqrt(n);
}
