import { unitHash } from "../random";
import type { Vec3 } from "../types";
import {
  boundingRadius,
  GOLDEN_ANGLE,
  type LayoutGuide,
  type LayoutOptions,
  type LayoutResult,
} from "./common";
import { buildAdjacency, type LayoutGraph } from "./graph";

/** Spacing between neighbouring nodes on a shell, in world units. */
const NODE_SPACING = 3.4;
const FIRST_SHELL = 12;
const SHELL_GAP = 13;
/**
 * Shells are belts rather than whole spheres: nodes keep to within about 7 degrees of the
 * equator (|y| <= BELT of the shell radius). Seen from above, belts read as distinct orbits;
 * nested full spheres hide each other and merge into a single ball.
 */
const BELT = 0.12;
/** Shells the camera frames when a view opens; the rest are a zoom away. */
const FRAMED_SHELLS = 2;

/** The i-th of `count` directions spread evenly over the belt |y| <= BELT of the unit sphere. */
function beltDirection(i: number, count: number): Vec3 {
  if (count <= 1) return [1, 0, 0];
  const y = BELT * (1 - (2 * (i + 0.5)) / count);
  const r = Math.sqrt(1 - y * y);
  const theta = GOLDEN_ANGLE * i;
  return [Math.cos(theta) * r, y, Math.sin(theta) * r];
}

/** Hops from `start` to every node, following edges in either direction; -1 if unreachable. */
export function hopDistances(graph: LayoutGraph, start: number): Int32Array {
  const count = graph.ids.length;
  const hops = new Int32Array(count).fill(-1);
  if (start < 0 || start >= count) return hops;
  const { offsets, neighbours } = buildAdjacency(count, graph.edgeSource, graph.edgeTarget);
  const queue = new Uint32Array(count);
  let head = 0;
  let tail = 0;
  hops[start] = 0;
  queue[tail++] = start;
  while (head < tail) {
    const node = queue[head++]!;
    for (let k = offsets[node]!; k < offsets[node + 1]!; k += 1) {
      const next = neighbours[k]!;
      if (hops[next] === -1) {
        hops[next] = hops[node]! + 1;
        queue[tail++] = next;
      }
    }
  }
  return hops;
}

/** The focus: the requested node if present, otherwise the best connected one. */
function focusIndex(graph: LayoutGraph, focusId: string | null | undefined): number {
  if (focusId) {
    const found = graph.ids.indexOf(focusId);
    if (found >= 0) return found;
  }
  let best = -1;
  let bestDegree = -1;
  for (let i = 0; i < graph.ids.length; i += 1) {
    if (graph.degrees[i]! > bestDegree) {
      best = i;
      bestDegree = graph.degrees[i]!;
    }
  }
  return best;
}

/** Belt sort key: latitude band, then longitude, so nearby directions sort together. */
function directionKey([x, y, z]: Vec3, bands: number): number {
  const height = Math.min(1, Math.max(0, (y / BELT + 1) / 2));
  const band = Math.min(bands - 1, Math.floor(height * bands));
  const longitude = (Math.atan2(z, x) + Math.PI) / (2 * Math.PI);
  // Alternate the direction of travel in each band so neighbours across bands stay close.
  return band + (band % 2 === 0 ? longitude : 1 - longitude) * 0.999;
}

function circleAngle([x, , z]: Vec3): number {
  return Math.atan2(z, x);
}

/**
 * Relationship explorer: the focus node at the centre and everything else on shells by the
 * number of hops it takes to reach it. Children sit on the side of their parent, so branches
 * stay together. Nodes that cannot be reached form an outer halo rather than vanishing.
 */
export function relationsLayout(graph: LayoutGraph, options: LayoutOptions = {}): LayoutResult {
  const dimensions = options.dimensions ?? 3;
  const count = graph.ids.length;
  const positions = new Float32Array(count * 3);
  if (count === 0) return { positions, guides: [], radius: 0, framing: 0 };

  const focus = focusIndex(graph, options.focusId);
  const hops = hopDistances(graph, focus);
  const { offsets, neighbours } = buildAdjacency(count, graph.edgeSource, graph.edgeTarget);

  const shells: number[][] = [];
  const unreachable: number[] = [];
  for (let i = 0; i < count; i += 1) {
    const hop = hops[i]!;
    if (hop < 0) unreachable.push(i);
    else (shells[hop] ??= []).push(i);
  }

  // Unit direction of every placed node, so the next shell can follow its parents.
  const directions = new Float64Array(count * 3);
  const radii: number[] = [0];
  const guides: LayoutGuide[] = [];

  for (let hop = 1; hop < shells.length; hop += 1) {
    const shell = shells[hop] ?? [];
    const m = shell.length;
    const needed =
      dimensions === 3
        ? NODE_SPACING * Math.sqrt(m / (4 * Math.PI * BELT))
        : (NODE_SPACING * m) / (2 * Math.PI);
    const radius = Math.max(
      hop === 1 ? FIRST_SHELL : radii[hop - 1]! + SHELL_GAP,
      needed,
      (radii[hop - 1] ?? 0) + SHELL_GAP,
    );
    radii[hop] = radius;

    // Each node wants the direction of its first parent on the previous shell.
    const wanted: Vec3[] = shell.map((node, k) => {
      if (hop === 1) return beltDirection(k, m);
      for (let k = offsets[node]!; k < offsets[node + 1]!; k += 1) {
        const parent = neighbours[k]!;
        if (hops[parent] === hop - 1) {
          return [
            directions[parent * 3]!,
            directions[parent * 3 + 1]!,
            directions[parent * 3 + 2]!,
          ];
        }
      }
      return beltDirection(k, m);
    });

    // Evenly spread slots, matched to nodes by sorting both along the same path over the
    // sphere (or circle): O(m log m), and children end up near their parents.
    const slots: Vec3[] = [];
    for (let s = 0; s < m; s += 1) {
      if (dimensions === 3) slots.push(beltDirection(s, m));
      else {
        const angle = (2 * Math.PI * s) / m;
        slots.push([Math.cos(angle), 0, Math.sin(angle)]);
      }
    }
    // The belt is about 2 * PI wide and 2 * BELT high, so it gets few, long bands.
    const bands = Math.max(1, Math.round(Math.sqrt((m * BELT) / Math.PI)));
    const key = dimensions === 3 ? (v: Vec3) => directionKey(v, bands) : circleAngle;
    const nodeOrder = shell
      .map((node, k) => ({ node, key: key(wanted[k]!), tie: graph.ids[node]! }))
      .sort((a, b) => a.key - b.key || (a.tie < b.tie ? -1 : 1));
    const slotOrder = slots.map((slot) => ({ slot, key: key(slot) })).sort((a, b) => a.key - b.key);

    nodeOrder.forEach(({ node }, k) => {
      const [x, y, z] = slotOrder[k]!.slot;
      directions.set([x, y, z], node * 3);
      positions.set([x * radius, y * radius, z * radius], node * 3);
    });
    guides.push({
      type: "ring",
      center: [0, 0, 0],
      radius,
      axis: "y",
      label: hop === 1 ? "1 hop" : `${hop} hops`,
      strong: hop === 1,
    });
  }

  if (unreachable.length > 0) {
    const halo = (radii[radii.length - 1] ?? 0) + SHELL_GAP * 1.8;
    const haloRadius = Math.max(halo, (NODE_SPACING * unreachable.length) / (2 * Math.PI * 2));
    unreachable.sort((a, b) => (graph.ids[a]! < graph.ids[b]! ? -1 : 1));
    unreachable.forEach((node, k) => {
      const angle = (2 * Math.PI * k) / unreachable.length;
      // A belt rather than a single circle, so a crowded halo does not overlap itself.
      const lane = (k % 3) - 1;
      const lift = dimensions === 3 ? (unitHash(graph.ids[node]!, 3) - 0.5) * 4 : 0;
      const r = haloRadius + lane * 1.6;
      positions.set([Math.cos(angle) * r, lift, Math.sin(angle) * r], node * 3);
    });
    guides.push({
      type: "ring",
      center: [0, 0, 0],
      radius: haloRadius,
      axis: "y",
      label: "Not connected",
    });
  }

  // Frame the focus and the shells nearest it: the view is about one node's surroundings, and
  // outer shells and the halo of unconnected nodes may run past the edges (zoom out for them).
  const shellRadius = radii[Math.min(FRAMED_SHELLS, radii.length - 1)] ?? 0;
  const bound = boundingRadius(positions);
  return {
    positions,
    guides,
    radius: bound,
    framing: shellRadius > 0 ? Math.min(bound, shellRadius * 1.15) : bound,
  };
}
