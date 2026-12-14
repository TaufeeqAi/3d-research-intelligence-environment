import { createRandom } from "./random";
import type {
  SceneEdge,
  SceneGraph,
  SceneGroup,
  SceneNode,
  SceneNodeKind,
  SceneReviewState,
} from "./types";

export interface SyntheticGraphOptions {
  nodes: number;
  /** Average edges started by each node; the total is about nodes x edgesPerNode. */
  edgesPerNode?: number;
  /** Communities; 0 leaves every node ungrouped. */
  groups?: number;
  seed?: number;
}

/** Share of each kind; the rest of the weight is papers. */
const KIND_MIX: ReadonlyArray<readonly [SceneNodeKind, number]> = [
  ["method", 0.18],
  ["model", 0.04],
  ["dataset", 0.08],
  ["benchmark", 0.03],
  ["metric", 0.05],
  ["task", 0.04],
  ["researcher", 0.08],
  ["institution", 0.02],
  ["software", 0.02],
  ["result", 0.04],
];

const REVIEW_MIX: ReadonlyArray<readonly [SceneReviewState, number]> = [
  ["proposed", 0.58],
  ["accepted", 0.3],
  ["mixed", 0.05],
  ["disputed", 0.05],
  ["rejected", 0.02],
];

function pick<T>(mix: ReadonlyArray<readonly [T, number]>, fallback: T, roll: number): T {
  let acc = 0;
  for (const [value, weight] of mix) {
    acc += weight;
    if (roll < acc) return value;
  }
  return fallback;
}

/** The predicate an edge between two kinds most plausibly carries. */
function predicateFor(source: SceneNodeKind, target: SceneNodeKind): [string, boolean] {
  if (source === "paper") {
    switch (target) {
      case "paper":
        return ["CITES", false];
      case "method":
      case "model":
        return ["PROPOSES", false];
      case "dataset":
      case "benchmark":
        return ["USES_DATASET", false];
      case "metric":
        return ["MEASURED_WITH", false];
      case "task":
        return ["EVALUATES_ON_TASK", false];
      case "researcher":
      case "institution":
        return ["AUTHORED_BY", false];
      case "result":
        return ["REPORTS", false];
      default:
        return ["MENTIONS", true];
    }
  }
  if ((source === "method" || source === "model") && (target === "method" || target === "model")) {
    return ["EXTENDS", false];
  }
  if (source === "result") return ["RESULT_FOR", true];
  return ["RELATED_TO", false];
}

/**
 * A synthetic graph with the shape of a research corpus: papers citing papers inside loose
 * communities, entities shared across papers, a long tail of degrees. Labels say "Synthetic"
 * so a screenshot of it can never pass for extracted findings.
 */
export function generateSyntheticGraph(options: SyntheticGraphOptions): SceneGraph {
  const count = Math.max(0, Math.floor(options.nodes));
  const edgesPerNode = Math.max(0, options.edgesPerNode ?? 3);
  const groupCount = Math.max(
    0,
    Math.floor(options.groups ?? Math.max(1, Math.round(count / 220))),
  );
  const random = createRandom(options.seed ?? 1);

  const groups: SceneGroup[] = Array.from({ length: groupCount }, (_, g) => ({
    id: `g${g}`,
    label: `Synthetic theme ${g + 1}`,
    size: 0,
  }));
  const groupSizes = new Array<number>(groupCount).fill(0);
  const members: number[][] = Array.from({ length: groupCount }, () => []);

  const nodes: SceneNode[] = [];
  for (let i = 0; i < count; i += 1) {
    const kind = pick(KIND_MIX, "paper", random());
    const group = groupCount > 0 && random() < 0.92 ? Math.floor(random() * groupCount) : -1;
    if (group >= 0) {
      groupSizes[group] = (groupSizes[group] ?? 0) + 1;
      members[group]!.push(i);
    }
    const year = kind === "paper" || kind === "result" ? 2012 + Math.floor(random() * 14) : null;
    const serial = String(i + 1).padStart(4, "0");
    nodes.push({
      id: `n${i}`,
      label: `Synthetic ${kind.replace("_", " ")} ${serial}`,
      kind,
      year,
      group: group >= 0 ? `g${group}` : null,
      flagged: kind === "paper" && random() < 0.004,
    });
  }

  const edges: SceneEdge[] = [];
  const seen = new Set<string>();
  const degree = new Array<number>(count).fill(0);
  const target = Math.round(count * edgesPerNode);
  let attempts = 0;
  const papers = nodes.flatMap((node, i) => (node.kind === "paper" ? [i] : []));
  while (edges.length < target && attempts < target * 4 && count > 1) {
    attempts += 1;
    // Most statements start at a paper (it cites, proposes, uses, reports), as in a corpus.
    const a =
      papers.length > 0 && random() < 0.85
        ? papers[Math.floor(random() * papers.length)]!
        : Math.floor(random() * count);
    const groupId = nodes[a]!.group;
    let b: number;
    // Mostly inside the community, sometimes a bridge to anywhere; prefer well-connected
    // targets so degrees follow a long tail, as citations do.
    if (groupId && random() < 0.9) {
      const pool = members[Number(groupId.slice(1))]!;
      b = pool[Math.floor(Math.pow(random(), 1.8) * pool.length)]!;
    } else {
      b = Math.floor(Math.pow(random(), 1.6) * count);
    }
    if (a === b) continue;
    const key = a < b ? `${a}:${b}` : `${b}:${a}`;
    if (seen.has(key)) continue;
    seen.add(key);
    const source = nodes[a]!;
    const targetNode = nodes[b]!;
    const [predicate, structural] = predicateFor(source.kind, targetNode.kind);
    degree[a] = (degree[a] ?? 0) + 1;
    degree[b] = (degree[b] ?? 0) + 1;
    edges.push({
      id: `e${edges.length}`,
      source: source.id,
      target: targetNode.id,
      predicate,
      structural,
      weight: 1 + Math.floor(Math.pow(random(), 3) * 6),
      evidenceCount: structural ? 0 : 1 + Math.floor(random() * 4),
      review: structural ? null : pick(REVIEW_MIX, "proposed", random()),
    });
  }

  for (let i = 0; i < count; i += 1) nodes[i]!.degree = degree[i] ?? 0;
  // An entity's year is the earliest year of a paper that touches it, as the API reports it.
  const firstYear = new Map<string, number>();
  const byId = new Map(nodes.map((node) => [node.id, node]));
  for (const edge of edges) {
    for (const [from, to] of [
      [edge.source, edge.target],
      [edge.target, edge.source],
    ] as const) {
      const year = byId.get(from)?.year;
      if (byId.get(from)?.kind !== "paper" || year == null) continue;
      firstYear.set(to, Math.min(firstYear.get(to) ?? Infinity, year));
    }
  }
  for (const node of nodes) {
    if (node.year == null && firstYear.has(node.id)) node.year = firstYear.get(node.id)!;
  }
  for (let g = 0; g < groupCount; g += 1) groups[g]!.size = groupSizes[g] ?? 0;

  return { nodes, edges, groups };
}
