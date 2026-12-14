import type { SceneNodeKind, SceneReviewState } from "./types";

/**
 * Visual vocabulary of the scene: what each kind of node looks like and how each edge is
 * drawn. The page reads these same helpers to draw its legend, so the two never disagree.
 *
 * Identity is carried by geometry first and colour second: every kind family has its own
 * shape, so the map stays readable without colour (colour-vision deficiency, print, high
 * contrast).
 *
 * Colour. A node map is read like a scatter plot - any two kinds can sit side by side - so the
 * categorical hues were validated on every pair, not only neighbours, against the canvas
 * surface #060912 (dataviz validate_palette.js --mode dark --surface "#060912" --pairs all):
 *
 *   #338ced, #e76624, #00a888  -> ALL CHECKS PASS
 *     lightness band OK, chroma OK, worst CVD dE 12.8 (deutan, aqua/orange),
 *     worst normal-vision dE 19.4 (aqua/blue), contrast >= 3:1 on the surface.
 *
 * No set of four hues from the palette passes every pair on this surface (all 70 sets of four
 * were tried), so only the three main families get a hue: papers, methods and data. Every
 * other kind is a neutral, told apart by its shape and by lightness. Red is reserved for
 * status: a disputed statement or a flagged (retracted) paper.
 */

export type SceneShape =
  | "sphere"
  | "octahedron"
  | "box"
  | "tetrahedron"
  | "cone"
  | "icosahedron"
  | "dodecahedron"
  | "orb"
  | "torus"
  | "diamond";

export interface KindStyle {
  /** sRGB hex. */
  color: string;
  shape: SceneShape;
  /** Singular, sentence case, for legends and descriptions. */
  label: string;
  /** Relative size before degree scaling; records are drawn smaller than what they record. */
  size: number;
}

/** The categorical hues (fixed order; validated as a set, see above). */
export const SCENE_HUES = {
  blue: "#338ced",
  orange: "#e76624",
  aqua: "#00a888",
} as const;

/** Neutrals for kinds without a hue of their own, and the reserved status reds. */
export const SCENE_NEUTRALS = {
  silver: "#c3cad8",
  slate: "#8d97ab",
  ivory: "#efe6cc",
  structural: "#4a5468",
} as const;

export const SCENE_STATUS = {
  disputed: "#eb6263",
  flagged: "#dc3c3d",
} as const;

/** Canvas colours. Text on the canvas wears text inks, never a series colour. */
export const SCENE_SURFACE = {
  background: "#060912",
  text: "#e8eef9",
  textMuted: "#9aa6bd",
  guide: "#1c2c48",
  guideStrong: "#2b4672",
} as const;

const KIND_STYLES: Record<SceneNodeKind, KindStyle> = {
  paper: { color: SCENE_HUES.blue, shape: "sphere", label: "Paper", size: 0.86 },
  method: { color: SCENE_HUES.orange, shape: "octahedron", label: "Method", size: 1 },
  model: { color: SCENE_HUES.orange, shape: "octahedron", label: "Model", size: 1 },
  dataset: { color: SCENE_HUES.aqua, shape: "box", label: "Dataset", size: 0.9 },
  benchmark: { color: SCENE_HUES.aqua, shape: "box", label: "Benchmark", size: 0.9 },
  metric: { color: SCENE_NEUTRALS.silver, shape: "tetrahedron", label: "Metric", size: 0.95 },
  task: { color: SCENE_NEUTRALS.silver, shape: "cone", label: "Task", size: 0.9 },
  software: { color: SCENE_NEUTRALS.silver, shape: "dodecahedron", label: "Software", size: 0.85 },
  hardware: { color: SCENE_NEUTRALS.silver, shape: "dodecahedron", label: "Hardware", size: 0.85 },
  researcher: {
    color: SCENE_NEUTRALS.silver,
    shape: "icosahedron",
    label: "Researcher",
    size: 0.8,
  },
  institution: {
    color: SCENE_NEUTRALS.silver,
    shape: "icosahedron",
    label: "Institution",
    size: 0.85,
  },
  venue: { color: SCENE_NEUTRALS.silver, shape: "icosahedron", label: "Venue", size: 0.85 },
  paper_version: { color: SCENE_NEUTRALS.slate, shape: "orb", label: "Paper version", size: 0.6 },
  experiment: { color: SCENE_NEUTRALS.slate, shape: "torus", label: "Experiment", size: 0.65 },
  result: { color: SCENE_NEUTRALS.slate, shape: "orb", label: "Result", size: 0.5 },
  claim: { color: SCENE_NEUTRALS.slate, shape: "torus", label: "Claim", size: 0.6 },
  evidence: { color: SCENE_NEUTRALS.ivory, shape: "diamond", label: "Evidence span", size: 0.6 },
};

/** Kinds in legend order: hued families first, then neutrals, then records. */
export const KIND_ORDER: readonly SceneNodeKind[] = [
  "paper",
  "method",
  "model",
  "dataset",
  "benchmark",
  "metric",
  "task",
  "software",
  "hardware",
  "researcher",
  "institution",
  "venue",
  "paper_version",
  "experiment",
  "result",
  "claim",
  "evidence",
];

export function kindStyle(kind: SceneNodeKind): KindStyle {
  // Unknown kinds can only arrive through an unchecked cast; draw them as a neutral orb.
  return KIND_STYLES[kind] ?? { color: SCENE_NEUTRALS.slate, shape: "orb", label: kind, size: 0.6 };
}

// ------------------------------------------------------------------------------ edges
export type EdgeFamilyId =
  "citation" | "lineage" | "evaluation" | "people" | "related" | "structural";

export interface EdgeFamily {
  id: EdgeFamilyId;
  label: string;
  color: string;
  predicates: readonly string[];
}

/** Predicate families; an edge takes its family's colour (hues shared with node families). */
export const EDGE_FAMILIES: readonly EdgeFamily[] = [
  { id: "citation", label: "Citation", color: SCENE_HUES.blue, predicates: ["CITES"] },
  {
    id: "lineage",
    label: "Method lineage",
    color: SCENE_HUES.orange,
    predicates: ["PROPOSES", "EXTENDS", "VARIANT_OF", "COMPARES_AGAINST"],
  },
  {
    id: "evaluation",
    label: "Data and evaluation",
    color: SCENE_HUES.aqua,
    predicates: [
      "USES_DATASET",
      "EVALUATES_ON_TASK",
      "MEASURED_WITH",
      "REPORTS",
      "INTRODUCES_DATASET",
      "INTRODUCES_METRIC",
    ],
  },
  {
    id: "people",
    label: "People and institutions",
    color: SCENE_NEUTRALS.silver,
    predicates: ["AUTHORED_BY", "AFFILIATED_WITH"],
  },
  { id: "related", label: "Related", color: SCENE_NEUTRALS.ivory, predicates: ["RELATED_TO"] },
  {
    id: "structural",
    label: "Record structure",
    color: SCENE_NEUTRALS.structural,
    predicates: ["HAS_VERSION", "HAS_EXPERIMENT", "HAS_RESULT", "RESULT_FOR", "MENTIONS"],
  },
];

const FAMILY_BY_PREDICATE = new Map<string, EdgeFamilyId>(
  EDGE_FAMILIES.flatMap((family) => family.predicates.map((p) => [p, family.id] as const)),
);

const FAMILY_BY_ID = new Map<EdgeFamilyId, EdgeFamily>(EDGE_FAMILIES.map((f) => [f.id, f]));

/** The family of a predicate; a predicate the scene does not know reads as `related`. */
export function edgeFamily(predicate: string): EdgeFamilyId {
  return FAMILY_BY_PREDICATE.get(predicate) ?? "related";
}

export function edgeFamilyStyle(id: EdgeFamilyId): EdgeFamily {
  // Every id is in the table; the fallback only satisfies the type checker.
  return FAMILY_BY_ID.get(id) ?? EDGE_FAMILIES[4]!;
}

// ---------------------------------------------------------------------- review states
export type EdgeTreatment =
  "accepted" | "proposed" | "mixed" | "disputed" | "rejected" | "structural";

export interface ReviewStyle {
  label: string;
  description: string;
  /** Line pattern: solid, or dashes of the given world-space length and gap. */
  dash: readonly [number, number] | null;
  /** Line width in CSS pixels before the high-contrast boost. */
  width: number;
  /** Brightness of the line relative to its family colour. */
  intensity: number;
  /** Colour mixed into the family colour, e.g. red for a disputed statement. */
  tint: string | null;
  tintAmount: number;
}

const REVIEW_STYLES: Record<EdgeTreatment, ReviewStyle> = {
  accepted: {
    label: "Accepted",
    description: "Solid bright line: a reviewer accepted the statement.",
    dash: null,
    width: 1.7,
    intensity: 1,
    tint: null,
    tintAmount: 0,
  },
  proposed: {
    label: "Proposed",
    description: "Dashed line: extracted or inferred, not yet reviewed.",
    dash: [0.9, 0.6],
    width: 1.3,
    intensity: 0.72,
    tint: null,
    tintAmount: 0,
  },
  mixed: {
    label: "Mixed",
    description: "Long dashes: the statements behind the edge have different review states.",
    dash: [2.2, 0.7],
    width: 1.5,
    intensity: 0.85,
    tint: null,
    tintAmount: 0,
  },
  disputed: {
    label: "Disputed",
    description: "Red-tinted solid line: a reviewer disputed the statement.",
    dash: null,
    width: 1.9,
    intensity: 1,
    tint: SCENE_STATUS.disputed,
    tintAmount: 0.7,
  },
  rejected: {
    label: "Rejected",
    description: "Faint red dashes: a reviewer rejected the statement.",
    dash: [0.5, 0.9],
    width: 1.1,
    intensity: 0.5,
    tint: SCENE_STATUS.disputed,
    tintAmount: 0.6,
  },
  structural: {
    label: "Record structure",
    description: "Thin dim line: restates a record, makes no scientific statement.",
    dash: null,
    width: 0.9,
    intensity: 0.55,
    tint: null,
    tintAmount: 0,
  },
};

/** How a statement's review state is drawn; `null` (no review) draws as proposed. */
export function reviewStyle(state: SceneReviewState | null | undefined): ReviewStyle {
  return REVIEW_STYLES[state ?? "proposed"];
}

export function treatmentStyle(treatment: EdgeTreatment): ReviewStyle {
  return REVIEW_STYLES[treatment];
}

export const EDGE_TREATMENTS: readonly EdgeTreatment[] = [
  "structural",
  "accepted",
  "mixed",
  "proposed",
  "rejected",
  "disputed",
];

export function edgeTreatment(
  structural: boolean | undefined,
  review: SceneReviewState | null | undefined,
): EdgeTreatment {
  if (structural) return "structural";
  return review ?? "proposed";
}
