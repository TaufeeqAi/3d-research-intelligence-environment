import type { SceneNodeKind } from "../types";
import { boundingRadius, type LayoutGuide, type LayoutOptions, type LayoutResult } from "./common";
import type { LayoutGraph } from "./graph";

/**
 * Sectors of the timeline tunnel (lanes in 2D). Each kind family keeps the same angle in every
 * year, so a family reads as a stripe running through time.
 */
const SECTORS: readonly (readonly SceneNodeKind[])[] = [
  ["paper"],
  ["method", "model"],
  ["dataset", "benchmark"],
  ["metric", "task", "software", "hardware"],
  ["researcher", "institution", "venue"],
  ["paper_version", "experiment", "result", "claim", "evidence"],
];

const SECTOR_OF = new Map<SceneNodeKind, number>(
  SECTORS.flatMap((kinds, s) => kinds.map((kind) => [kind, s] as const)),
);

const SPACING = 1.9;
const INNER_RADIUS = 9;
const ROW_GAP = 1.7;
/** Share of each sector left empty, so neighbouring stripes do not touch. */
const SECTOR_MARGIN = 0.12;

export function timelineSector(kind: SceneNodeKind): number {
  return SECTOR_OF.get(kind) ?? SECTORS.length - 1;
}

/**
 * Years along the axis: one step per year, compressed for long spans. A crowded year gets a
 * wider slab (several columns along the axis) so the tunnel grows longer rather than taller.
 */
function yearStep(span: number, crowdedCell: number, dimensions: 2 | 3): number {
  if (span > 50) return 350 / span;
  // A ring row holds several nodes per column, a flat lane only one, so lanes need more columns
  // to keep a busy year from becoming a tall, thin stack.
  const columns =
    dimensions === 3
      ? Math.min(6, Math.ceil(Math.sqrt(crowdedCell / 12)))
      : Math.min(10, Math.ceil(Math.sqrt(crowdedCell / 5)));
  return Math.max(7, (Math.max(1, columns) * SPACING) / 0.8);
}

function labelEvery(span: number): number {
  if (span <= 30) return 1;
  if (span <= 80) return 5;
  return 10;
}

/**
 * Research timeline: a tunnel along the x axis, one ring per year, with each kind family at a
 * fixed angle. Entities sit at the earliest year of a paper that touches them (the caller's
 * `year`). Nodes without a year gather on an "Undated" ring before the first year.
 */
export function timelineLayout(graph: LayoutGraph, options: LayoutOptions = {}): LayoutResult {
  const dimensions = options.dimensions ?? 3;
  const count = graph.ids.length;
  const positions = new Float32Array(count * 3);
  if (count === 0) return { positions, guides: [], radius: 0, framing: 0 };

  let minYear = Infinity;
  let maxYear = -Infinity;
  for (let i = 0; i < count; i += 1) {
    const year = graph.years[i]!;
    if (Number.isNaN(year)) continue;
    minYear = Math.min(minYear, year);
    maxYear = Math.max(maxYear, year);
  }
  const dated = Number.isFinite(minYear);
  if (!dated) {
    minYear = 0;
    maxYear = 0;
  }
  const span = Math.max(0, maxYear - minYear);

  // Cells of (year slot, sector), filled in a stable order: best connected first, then by id.
  const cells = new Map<string, number[]>();
  let crowdedCell = 0;
  for (let i = 0; i < count; i += 1) {
    const year = graph.years[i]!;
    const slot = Number.isNaN(year) ? "undated" : String(Math.round(year));
    const key = `${slot}|${timelineSector(graph.kinds[i]!)}`;
    let cell = cells.get(key);
    if (!cell) {
      cell = [];
      cells.set(key, cell);
    }
    cell.push(i);
    crowdedCell = Math.max(crowdedCell, cell.length);
  }

  const step = yearStep(span, crowdedCell, dimensions);
  const mid = (minYear + maxYear) / 2;
  const undatedX = dated ? (minYear - mid) * step - step * 2.5 : 0;
  const xOf = (year: number) => (Number.isNaN(year) ? undatedX : (year - mid) * step);

  let outerRadius = INNER_RADIUS;
  const sectorWidth = (2 * Math.PI) / SECTORS.length;
  const laneDepth = new Array<number>(SECTORS.length).fill(0);

  // Columns along the axis within one year's slab. 2D lanes also need to know how deep the
  // fullest cell of each lane is before placing anything.
  const columns = Math.max(1, Math.floor((step * 0.8) / SPACING));
  const columnOffset = (column: number) => (column - (columns - 1) / 2) * SPACING;
  if (dimensions === 2) {
    for (const [key, cell] of cells) {
      const sector = Number(key.split("|")[1]);
      laneDepth[sector] = Math.max(laneDepth[sector]!, Math.ceil(cell.length / columns));
    }
  }
  const laneOffsets: number[] = [];
  let laneCursor = 0;
  for (let s = 0; s < SECTORS.length; s += 1) {
    laneOffsets.push(laneCursor);
    laneCursor += Math.max(1, laneDepth[s]!) * SPACING + SPACING * 2;
  }
  const laneCentre = laneCursor / 2;

  for (const [key, cell] of cells) {
    const sector = Number(key.split("|")[1]);
    cell.sort(
      (a, b) => graph.degrees[b]! - graph.degrees[a]! || (graph.ids[a]! < graph.ids[b]! ? -1 : 1),
    );
    if (dimensions === 3) {
      const start = sector * sectorWidth + sectorWidth * SECTOR_MARGIN * 0.5;
      const usable = sectorWidth * (1 - SECTOR_MARGIN);
      let k = 0;
      for (let row = 0; k < cell.length; row += 1) {
        const radius = INNER_RADIUS + row * ROW_GAP;
        const capacity = Math.max(1, Math.floor((usable * radius) / SPACING)) * columns;
        const inRow = Math.min(capacity, cell.length - k);
        const arcs = Math.ceil(inRow / columns);
        for (let j = 0; j < inRow; j += 1, k += 1) {
          const node = cell[k]!;
          const angle = start + (usable * (Math.floor(j / columns) + 0.5)) / arcs;
          // With a single column, alternate rows a little along the axis instead, so a busy
          // year still reads as a slab rather than a flat disc.
          const shift = columns > 1 ? columnOffset(j % columns) : ((row % 3) - 1) * step * 0.16;
          const x = xOf(graph.years[node]!) + shift;
          positions.set([x, Math.cos(angle) * radius, Math.sin(angle) * radius], node * 3);
        }
        outerRadius = Math.max(outerRadius, radius);
      }
    } else {
      cell.forEach((node, k) => {
        const column = k % columns;
        const row = Math.floor(k / columns);
        const x = xOf(graph.years[node]!) + columnOffset(column);
        const z = laneOffsets[sector]! + SPACING + row * SPACING - laneCentre;
        positions.set([x, 0, z], node * 3);
      });
    }
  }

  const guides: LayoutGuide[] = [];
  const every = labelEvery(span);
  const tunnel = outerRadius + 2.5;
  const years: number[] = [];
  if (dated) for (let y = minYear; y <= maxYear; y += 1) years.push(y);
  const hasUndated = Array.from(graph.years).some((year) => Number.isNaN(year));

  for (const year of years) {
    const labelled = (year - minYear) % every === 0 || year === maxYear;
    const strong = year % 10 === 0;
    const label = labelled ? String(year) : undefined;
    if (dimensions === 3) {
      guides.push({
        type: "ring",
        center: [xOf(year), 0, 0],
        radius: tunnel,
        axis: "x",
        label,
        strong,
      });
    } else {
      guides.push({
        type: "axis",
        from: [xOf(year), 0, -laneCentre],
        to: [xOf(year), 0, laneCentre],
        label,
        strong,
      });
    }
  }
  if (hasUndated) {
    if (dimensions === 3) {
      guides.push({
        type: "ring",
        center: [undatedX, 0, 0],
        radius: tunnel,
        axis: "x",
        label: "Undated",
      });
    } else {
      guides.push({
        type: "axis",
        from: [undatedX, 0, -laneCentre],
        to: [undatedX, 0, laneCentre],
        label: "Undated",
      });
    }
  }
  if (years.length > 0) {
    const first = xOf(years[0]!) - step;
    const last = xOf(years[years.length - 1]!) + step;
    guides.push(
      dimensions === 3
        ? { type: "axis", from: [first, 0, 0], to: [last, 0, 0] }
        : {
            type: "axis",
            from: [first, 0, laneCentre + SPACING],
            to: [last, 0, laneCentre + SPACING],
          },
    );
  }

  const bound = boundingRadius(positions);
  // The whole span of years stays in view: frame the length and the breadth separately.
  let halfLength = 0;
  for (let i = 0; i < count; i += 1) halfLength = Math.max(halfLength, Math.abs(positions[i * 3]!));
  const breadth = dimensions === 3 ? tunnel : laneCentre + SPACING;
  return {
    positions,
    guides,
    radius: bound,
    framing: halfLength + step * 0.5,
    breadth,
  };
}
