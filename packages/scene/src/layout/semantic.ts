import { unitHash } from "../random";
import {
  boundingRadius,
  framingRadius,
  normalisePositions,
  targetRadius,
  type LayoutOptions,
  type LayoutResult,
} from "./common";
import { buildAdjacency, type LayoutGraph } from "./graph";

/**
 * Semantic map: positions come from the caller (a projection of text vectors). The scene only
 * centres and scales them. A node without a position of its own sits at the mean of its
 * positioned neighbours; one with none of those waits on an outer ring, visibly apart, rather
 * than being given a place that would look meaningful.
 *
 * Nearness here reflects whatever the vectors encode (shared words, for a lexical embedder) and
 * is never evidence that two works agree or are related.
 */
export function semanticLayout(graph: LayoutGraph, options: LayoutOptions = {}): LayoutResult {
  const dimensions = options.dimensions ?? 3;
  const count = graph.ids.length;
  const positions = new Float32Array(count * 3);
  if (count === 0) return { positions, guides: [], radius: 0, framing: 0 };

  const anchors = options.anchors ?? new Map();
  const anchored = new Uint8Array(count);
  let anchoredCount = 0;
  const anchoredPositions: number[] = [];
  const anchoredIndex: number[] = [];

  for (let i = 0; i < count; i += 1) {
    const anchor = anchors.get(graph.ids[i]!);
    if (!anchor || !anchor.every((value: number) => Number.isFinite(value))) continue;
    anchored[i] = 1;
    anchoredCount += 1;
    anchoredIndex.push(i);
    // In 2D the first two components (the strongest) span the plane.
    if (dimensions === 3) anchoredPositions.push(anchor[0], anchor[1], anchor[2]);
    else anchoredPositions.push(anchor[0], 0, anchor[1]);
  }

  const radius = targetRadius(count, dimensions);
  const scaled = Float32Array.from(anchoredPositions);
  if (anchoredCount > 1) normalisePositions(scaled, radius);
  else scaled.fill(0);
  anchoredIndex.forEach((node, k) => {
    positions.set([scaled[k * 3]!, scaled[k * 3 + 1]!, scaled[k * 3 + 2]!], node * 3);
  });

  const { offsets, neighbours } = buildAdjacency(count, graph.edgeSource, graph.edgeTarget);
  const outer: number[] = [];
  for (let i = 0; i < count; i += 1) {
    if (anchored[i]) continue;
    let sx = 0;
    let sy = 0;
    let sz = 0;
    let n = 0;
    for (let k = offsets[i]!; k < offsets[i + 1]!; k += 1) {
      const other = neighbours[k]!;
      if (!anchored[other]) continue;
      sx += positions[other * 3]!;
      sy += positions[other * 3 + 1]!;
      sz += positions[other * 3 + 2]!;
      n += 1;
    }
    if (n === 0) {
      outer.push(i);
      continue;
    }
    // A small, stable offset keeps entities that share the same papers from stacking exactly.
    const id = graph.ids[i]!;
    const jitter = 1.4;
    positions.set(
      [
        sx / n + (unitHash(id, 1) - 0.5) * jitter,
        dimensions === 3 ? sy / n + (unitHash(id, 2) - 0.5) * jitter : 0,
        sz / n + (unitHash(id, 3) - 0.5) * jitter,
      ],
      i * 3,
    );
  }

  if (outer.length > 0) {
    const ring = Math.max(radius * 1.35, boundingRadius(positions) + 6);
    outer.sort((a, b) => (graph.ids[a]! < graph.ids[b]! ? -1 : 1));
    outer.forEach((node, k) => {
      const angle = (2 * Math.PI * k) / outer.length;
      positions.set([Math.cos(angle) * ring, 0, Math.sin(angle) * ring], node * 3);
    });
  }

  const bound = boundingRadius(positions);
  return {
    positions,
    guides: [
      { type: "floor", y: dimensions === 3 ? -radius * 1.15 : -0.6, size: bound * 3 },
      ...(outer.length > 0
        ? [
            {
              type: "ring" as const,
              center: [0, 0, 0] as const,
              radius: Math.max(radius * 1.35, bound),
              axis: "y" as const,
              label: "No position",
            },
          ]
        : []),
    ],
    radius: bound,
    framing: outer.length > 0 ? bound : framingRadius(positions),
  };
}
