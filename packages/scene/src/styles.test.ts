import { describe, expect, it } from "vitest";

import {
  EDGE_FAMILIES,
  KIND_ORDER,
  SCENE_HUES,
  SCENE_STATUS,
  edgeFamily,
  edgeTreatment,
  kindStyle,
  reviewStyle,
} from "./styles";
import type { SceneNodeKind } from "./types";

const ALL_KINDS: readonly SceneNodeKind[] = [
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

const ONTOLOGY = [
  "CITES",
  "AUTHORED_BY",
  "AFFILIATED_WITH",
  "PROPOSES",
  "EXTENDS",
  "VARIANT_OF",
  "USES_DATASET",
  "EVALUATES_ON_TASK",
  "MEASURED_WITH",
  "COMPARES_AGAINST",
  "REPORTS",
  "INTRODUCES_DATASET",
  "INTRODUCES_METRIC",
  "RELATED_TO",
];
const STRUCTURAL = ["HAS_VERSION", "HAS_EXPERIMENT", "HAS_RESULT", "RESULT_FOR", "MENTIONS"];

describe("kind styles", () => {
  it("gives every kind a colour, a shape and a label, in legend order", () => {
    expect([...KIND_ORDER].sort()).toEqual([...ALL_KINDS].sort());
    for (const kind of ALL_KINDS) {
      const style = kindStyle(kind);
      expect(style.color).toMatch(/^#[0-9a-f]{6}$/);
      expect(style.label.length).toBeGreaterThan(0);
      expect(style.size).toBeGreaterThan(0);
    }
  });

  it("tells the main families apart by shape, not only by colour", () => {
    const shapes = new Set(
      (["paper", "method", "dataset", "metric", "task", "researcher", "software"] as const).map(
        (kind) => kindStyle(kind).shape,
      ),
    );
    expect(shapes.size).toBe(7);
  });

  it("never uses the reserved status red for a kind", () => {
    const reds = new Set<string>(Object.values(SCENE_STATUS));
    for (const kind of ALL_KINDS) expect(reds.has(kindStyle(kind).color)).toBe(false);
  });

  it("uses only the validated hues for hued kinds", () => {
    const hues = new Set<string>(Object.values(SCENE_HUES));
    expect(hues.has(kindStyle("paper").color)).toBe(true);
    expect(hues.has(kindStyle("method").color)).toBe(true);
    expect(hues.has(kindStyle("dataset").color)).toBe(true);
  });
});

describe("edge families", () => {
  it("maps every ontology predicate to a family other than structural", () => {
    for (const predicate of ONTOLOGY) expect(edgeFamily(predicate)).not.toBe("structural");
  });

  it("maps every structural predicate to the structural family", () => {
    for (const predicate of STRUCTURAL) expect(edgeFamily(predicate)).toBe("structural");
  });

  it("lists each predicate in exactly one family", () => {
    const listed = EDGE_FAMILIES.flatMap((family) => family.predicates);
    expect(new Set(listed).size).toBe(listed.length);
    expect([...listed].sort()).toEqual([...ONTOLOGY, ...STRUCTURAL].sort());
  });

  it("reads an unknown predicate as related", () => {
    expect(edgeFamily("SOMETHING_NEW")).toBe("related");
  });
});

describe("review styles", () => {
  it("draws unreviewed statements as proposed, dashed", () => {
    expect(reviewStyle(null)).toEqual(reviewStyle("proposed"));
    expect(reviewStyle("proposed").dash).not.toBeNull();
    expect(reviewStyle("accepted").dash).toBeNull();
  });

  it("tints disputed and rejected statements with the status red", () => {
    expect(reviewStyle("disputed").tint).toBe(SCENE_STATUS.disputed);
    expect(reviewStyle("rejected").tint).toBe(SCENE_STATUS.disputed);
    expect(reviewStyle("accepted").tint).toBeNull();
  });

  it("treats structural edges apart from review", () => {
    expect(edgeTreatment(true, "accepted")).toBe("structural");
    expect(edgeTreatment(false, undefined)).toBe("proposed");
    expect(edgeTreatment(undefined, "mixed")).toBe("mixed");
  });
});
