/**
 * How much space around a node a fly-to should show: the node and its visible neighbours, so a
 * selection is seen in its context rather than filling the screen on its own.
 *
 * The radius reaches the neighbour at the 85th percentile of distance rather than the farthest
 * one: a hub with one link across the whole map should not force the camera all the way out.
 * It never goes below a few node radii (a node without neighbours still gets breathing room)
 * and never above `cap`, the radius of the whole layout.
 */
export function neighbourhoodRadius(
  positions: Float32Array,
  index: number,
  neighbours: readonly number[],
  ownRadius: number,
  cap = Number.POSITIVE_INFINITY,
): number {
  const floor = Math.max(ownRadius * 6, 4);
  const x = positions[index * 3]!;
  const y = positions[index * 3 + 1]!;
  const z = positions[index * 3 + 2]!;
  const distances: number[] = [];
  for (const other of neighbours) {
    if (other === index || other * 3 + 2 >= positions.length) continue;
    distances.push(
      Math.hypot(
        positions[other * 3]! - x,
        positions[other * 3 + 1]! - y,
        positions[other * 3 + 2]! - z,
      ),
    );
  }
  if (distances.length === 0) return Math.min(floor, cap);
  distances.sort((a, b) => a - b);
  const reach = distances[Math.max(0, Math.ceil(distances.length * 0.85) - 1)]!;
  return Math.min(Math.max(floor, reach + ownRadius * 2), Math.max(cap, floor));
}
