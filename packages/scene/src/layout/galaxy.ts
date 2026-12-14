import { createRandom } from "../random";
import {
  boundingRadius,
  fibonacciDirection,
  framingRadius,
  normalisePositions,
  planeFromXY,
  sanitise,
  sunflowerPoint,
  targetRadius,
  type LayoutOptions,
  type LayoutResult,
} from "./common";
import type { LayoutGraph } from "./graph";

/** Simulation steps. Each costs O(nodes + edges), so big graphs can afford the full count. */
export function galaxyIterations(count: number): number {
  // Nodes start beside their community's anchor, so big graphs settle in fewer steps.
  if (count > 8000) return 160;
  if (count > 2000) return 220;
  return 300;
}

/** Distance within which nodes push each other apart, and the springs' rest lengths. */
const CUTOFF = 7;
const LINK_INSIDE = 4.5;
const LINK_ACROSS = 9;
const VELOCITY_DECAY = 0.38;

/** Where each community gathers: spread over a sphere (3D) or a disc (2D). */
function groupAnchors(groupCount: number, spread: number, dimensions: 2 | 3): Float64Array {
  const anchors = new Float64Array(groupCount * 3);
  for (let g = 0; g < groupCount; g += 1) {
    if (dimensions === 3) {
      const [x, y, z] = fibonacciDirection(g, groupCount);
      anchors.set([x * spread, y * spread, z * spread], g * 3);
    } else {
      const [x, y] = sunflowerPoint(g, groupCount);
      anchors.set([x * spread, y * spread, 0], g * 3);
    }
  }
  return anchors;
}

/**
 * How far apart community anchors must be for clusters not to overlap: a cluster of n nodes
 * packed at the repulsion distance is about CUTOFF * cbrt(n) across.
 */
function anchorSpread(groupSizes: readonly number[], dimensions: 2 | 3): number {
  const groups = groupSizes.length;
  if (groups <= 1) return 0;
  const largest = Math.max(...groupSizes);
  const clusterRadius =
    dimensions === 3 ? 0.62 * CUTOFF * Math.cbrt(largest) : 0.55 * CUTOFF * Math.sqrt(largest);
  // Neighbouring anchors on a sphere of radius R sit about R * sqrt(4 pi / groups) apart.
  const share = dimensions === 3 ? Math.sqrt((4 * Math.PI) / groups) : Math.sqrt(Math.PI / groups);
  return Math.max(clusterRadius * 1.6, (2.3 * clusterRadius) / share);
}

/**
 * Short-range repulsion through a spatial hash: every node pushes away the nodes within CUTOFF.
 * O(n) per step, where a Barnes-Hut tree costs O(n log n) with a large constant (about 65 ms a
 * step for 5,000 nodes in d3-force-3d, against a few here). Long-range structure comes from
 * the community anchors instead of from global repulsion.
 */
class Repulsion {
  private readonly heads: Int32Array;
  private readonly next: Int32Array;
  private readonly mask: number;

  constructor(private readonly count: number) {
    let size = 1;
    while (size < count * 2) size <<= 1;
    this.mask = size - 1;
    this.heads = new Int32Array(size);
    this.next = new Int32Array(count);
  }

  private bucket(ix: number, iy: number, iz: number): number {
    return (
      (Math.imul(ix, 73856093) ^ Math.imul(iy, 19349663) ^ Math.imul(iz, 83492791)) & this.mask
    );
  }

  apply(p: Float64Array, v: Float64Array, strength: number, dimensions: 2 | 3) {
    const { heads, next, count } = this;
    heads.fill(-1);
    for (let i = 0; i < count; i += 1) {
      const b = this.bucket(
        Math.floor(p[i * 3]! / CUTOFF),
        Math.floor(p[i * 3 + 1]! / CUTOFF),
        Math.floor(p[i * 3 + 2]! / CUTOFF),
      );
      next[i] = heads[b]!;
      heads[b] = i;
    }
    const offsets = dimensions === 3 ? FORWARD_3D : FORWARD_2D;
    for (let i = 0; i < count; i += 1) {
      const cx = Math.floor(p[i * 3]! / CUTOFF);
      const cy = Math.floor(p[i * 3 + 1]! / CUTOFF);
      const cz = Math.floor(p[i * 3 + 2]! / CUTOFF);
      // The node's own cell: only the nodes after it in the chain, so each pair counts once.
      for (let j = next[i]!; j !== -1; j = next[j]!) this.push(p, v, i, j, strength);
      // Half of the neighbouring cells: the other half sees this pair from the other side.
      for (let k = 0; k < offsets.length; k += 3) {
        const b = this.bucket(cx + offsets[k]!, cy + offsets[k + 1]!, cz + offsets[k + 2]!);
        for (let j = heads[b]!; j !== -1; j = next[j]!) this.push(p, v, i, j, strength);
      }
    }
  }

  private push(p: Float64Array, v: Float64Array, i: number, j: number, strength: number) {
    const ex = p[j * 3]! - p[i * 3]!;
    const ey = p[j * 3 + 1]! - p[i * 3 + 1]!;
    const ez = p[j * 3 + 2]! - p[i * 3 + 2]!;
    const d2 = ex * ex + ey * ey + ez * ez;
    if (d2 >= CUTOFF * CUTOFF || i === j) return;
    const d = Math.sqrt(d2) || 0.01;
    // Strongest when close, fading to nothing at the cutoff.
    const falloff = 1 - d / CUTOFF;
    const force = (strength * falloff * falloff) / d;
    // Two nodes at the very same spot are parted along x, in a stable direction.
    const fx = (d2 > 0 ? ex : 0.01 * (i < j ? 1 : -1)) * force;
    const fy = ey * force;
    const fz = ez * force;
    v[i * 3] = v[i * 3]! - fx;
    v[i * 3 + 1] = v[i * 3 + 1]! - fy;
    v[i * 3 + 2] = v[i * 3 + 2]! - fz;
    v[j * 3] = v[j * 3]! + fx;
    v[j * 3 + 1] = v[j * 3 + 1]! + fy;
    v[j * 3 + 2] = v[j * 3 + 2]! + fz;
  }
}

/** Neighbouring cells "after" a cell, in lexicographic order of offset (13 in 3D, 4 in 2D). */
function forwardOffsets(dimensions: 2 | 3): Int32Array {
  const list: number[] = [];
  const zRange = dimensions === 3 ? 1 : 0;
  for (let dx = -1; dx <= 1; dx += 1) {
    for (let dy = -1; dy <= 1; dy += 1) {
      for (let dz = -zRange; dz <= zRange; dz += 1) {
        const after = dx > 0 || (dx === 0 && (dy > 0 || (dy === 0 && dz > 0)));
        if (after) list.push(dx, dy, dz);
      }
    }
  }
  return Int32Array.from(list);
}

const FORWARD_3D = forwardOffsets(3);
const FORWARD_2D = forwardOffsets(2);

/**
 * Research galaxy: a force layout in which each community is drawn towards its own region of
 * space, so themes read as star clusters and the bridges between them stand out. Springs pull
 * linked nodes together (tighter inside a community), nodes keep their distance, and
 * ungrouped nodes drift towards the centre. Deterministic for a given graph and seed.
 *
 * Distance means "linked, or in the same community" here, never similarity of content.
 */
export function galaxyLayout(graph: LayoutGraph, options: LayoutOptions = {}): LayoutResult {
  const dimensions = options.dimensions ?? 3;
  const count = graph.ids.length;
  const positions = new Float32Array(count * 3);
  if (count === 0) return { positions, guides: [], radius: 0, framing: 0 };

  const random = createRandom(options.seed ?? 7);
  const groupCount = graph.groupIds.length;
  const groupSizes = new Array<number>(groupCount).fill(0);
  for (let i = 0; i < count; i += 1) {
    const g = graph.groups[i]!;
    if (g >= 0) groupSizes[g] = (groupSizes[g] ?? 0) + 1;
  }
  const spread = anchorSpread(groupSizes, dimensions);
  const anchors = groupAnchors(groupCount, spread, dimensions);

  const p = new Float64Array(count * 3);
  const v = new Float64Array(count * 3);
  const start = CUTOFF * Math.cbrt(Math.max(1, count)) * 0.5;
  for (let i = 0; i < count; i += 1) {
    const g = graph.groups[i]!;
    // Start near the anchor: the simulation then only has to settle, not to sort.
    const jitter = g >= 0 ? CUTOFF * Math.cbrt(groupSizes[g]!) * 0.6 : start;
    p[i * 3] = (g >= 0 ? anchors[g * 3]! : 0) + (random() - 0.5) * jitter;
    p[i * 3 + 1] = (g >= 0 ? anchors[g * 3 + 1]! : 0) + (random() - 0.5) * jitter;
    p[i * 3 + 2] =
      dimensions === 3 ? (g >= 0 ? anchors[g * 3 + 2]! : 0) + (random() - 0.5) * jitter : 0;
  }

  // Springs, with d3's bias: the end with fewer links moves more, so hubs stay put.
  const edges = graph.edgeSource.length;
  const linkCount = new Float64Array(count);
  for (let e = 0; e < edges; e += 1) {
    linkCount[graph.edgeSource[e]!]! += 1;
    linkCount[graph.edgeTarget[e]!]! += 1;
  }

  const repulsion = new Repulsion(count);
  const iterations = options.iterations ?? galaxyIterations(count);
  // Cooling from 1 to 0.001 over the run, as d3 does.
  const decay = 1 - Math.pow(0.001, 1 / iterations);
  let alpha = 1;
  for (let step = 0; step < iterations; step += 1) {
    alpha += (0 - alpha) * decay;

    for (let e = 0; e < edges; e += 1) {
      const s = graph.edgeSource[e]!;
      const t = graph.edgeTarget[e]!;
      const same = graph.groups[s]! >= 0 && graph.groups[s] === graph.groups[t];
      const rest = same ? LINK_INSIDE : LINK_ACROSS;
      const stiffness = (same ? 0.5 : 0.08) / Math.min(linkCount[s]!, linkCount[t]!);
      const dx = p[t * 3]! - p[s * 3]!;
      const dy = p[t * 3 + 1]! - p[s * 3 + 1]!;
      const dz = p[t * 3 + 2]! - p[s * 3 + 2]!;
      const d = Math.sqrt(dx * dx + dy * dy + dz * dz) || 0.01;
      const k = ((d - rest) / d) * alpha * stiffness;
      const bias = linkCount[s]! / (linkCount[s]! + linkCount[t]!);
      v[t * 3] = v[t * 3]! - dx * k * bias;
      v[t * 3 + 1] = v[t * 3 + 1]! - dy * k * bias;
      v[t * 3 + 2] = v[t * 3 + 2]! - dz * k * bias;
      v[s * 3] = v[s * 3]! + dx * k * (1 - bias);
      v[s * 3 + 1] = v[s * 3 + 1]! + dy * k * (1 - bias);
      v[s * 3 + 2] = v[s * 3 + 2]! + dz * k * (1 - bias);
    }

    repulsion.apply(p, v, 1.6 * alpha, dimensions);

    for (let i = 0; i < count; i += 1) {
      const g = graph.groups[i]!;
      // Grouped nodes are held by their anchor; ungrouped ones by a weak pull to the centre.
      const k = (g >= 0 ? 0.08 : 0.02) * alpha;
      const ax = g >= 0 ? anchors[g * 3]! : 0;
      const ay = g >= 0 ? anchors[g * 3 + 1]! : 0;
      const az = g >= 0 ? anchors[g * 3 + 2]! : 0;
      const o = i * 3;
      v[o] = (v[o]! + (ax - p[o]!) * k) * (1 - VELOCITY_DECAY);
      v[o + 1] = (v[o + 1]! + (ay - p[o + 1]!) * k) * (1 - VELOCITY_DECAY);
      v[o + 2] = dimensions === 3 ? (v[o + 2]! + (az - p[o + 2]!) * k) * (1 - VELOCITY_DECAY) : 0;
      p[o] = p[o]! + v[o]!;
      p[o + 1] = p[o + 1]! + v[o + 1]!;
      p[o + 2] = p[o + 2]! + v[o + 2]!;
    }
  }

  for (let i = 0; i < count * 3; i += 1) positions[i] = p[i]!;
  if (dimensions === 2) planeFromXY(positions);
  sanitise(positions);
  const radius = targetRadius(count, dimensions);
  normalisePositions(positions, radius);

  const bound = boundingRadius(positions);
  const framing = framingRadius(positions);
  return {
    positions,
    guides: [{ type: "floor", y: dimensions === 3 ? -framing * 1.2 : -0.6, size: framing * 3.2 }],
    radius: bound,
    framing,
  };
}

/**
 * Where nodes appear before the first layout arrives: each community on its anchor in a loose
 * cloud. Instant to compute, so the scene never opens on an empty sky; the galaxy layout then
 * condenses from here.
 */
export function seedLayout(graph: LayoutGraph, options: LayoutOptions = {}): LayoutResult {
  const dimensions = options.dimensions ?? 3;
  const count = graph.ids.length;
  const positions = new Float32Array(count * 3);
  const random = createRandom(options.seed ?? 7);
  const groupCount = graph.groupIds.length;
  const radius = targetRadius(count, dimensions);
  const anchors = groupAnchors(groupCount, radius * 0.7, dimensions);
  for (let i = 0; i < count; i += 1) {
    const group = graph.groups[i]!;
    const [dx, dy, dz] = fibonacciDirection(Math.floor(random() * 997), 997);
    const r = (group >= 0 ? radius * 0.22 : radius * 0.9) * Math.cbrt(random());
    const ox = group >= 0 ? anchors[group * 3]! : 0;
    const oy = group >= 0 ? anchors[group * 3 + 1]! : 0;
    const oz = group >= 0 ? anchors[group * 3 + 2]! : 0;
    positions[i * 3] = ox + dx * r;
    positions[i * 3 + 1] = oy + dy * r;
    positions[i * 3 + 2] = dimensions === 3 ? oz + dz * r : 0;
  }
  if (dimensions === 2) planeFromXY(positions);
  return {
    positions,
    guides: [],
    radius: boundingRadius(positions),
    framing: framingRadius(positions),
  };
}
