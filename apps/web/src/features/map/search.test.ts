import type { SceneNode } from "@research/scene";
import { describe, expect, it } from "vitest";

import { matchNodes } from "./search";

const node = (id: string, label: string, degree: number): SceneNode => ({
  id,
  label,
  kind: "paper",
  degree,
});

const nodes = [
  node("1", "Video diffusion models", 3),
  node("2", "Latent diffusion", 9),
  node("3", "Diffusion policy", 2),
  node("4", "Diffusion forcing", 2),
  node("5", "World models", 20),
];

describe("matchNodes", () => {
  it("puts labels that start with the text first, then the best linked", () => {
    expect(matchNodes(nodes, "diffusion").map((match) => match.id)).toEqual(["4", "3", "2", "1"]);
  });

  it("ignores case and surrounding spaces, and stops at the limit", () => {
    expect(matchNodes(nodes, "  MODELS ", 1).map((match) => match.id)).toEqual(["5"]);
  });

  it("matches nothing for empty text", () => {
    expect(matchNodes(nodes, "   ")).toEqual([]);
  });
});
