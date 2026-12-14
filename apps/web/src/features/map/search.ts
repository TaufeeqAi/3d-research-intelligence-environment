import type { SceneNode } from "@research/scene";

const MAX_MATCHES = 8;

/** Nodes whose label contains the text: labels that start with it first, then by links. */
export function matchNodes(nodes: readonly SceneNode[], text: string, limit = MAX_MATCHES) {
  const needle = text.trim().toLowerCase();
  if (!needle) return [];
  return nodes
    .map((node) => ({ node, at: node.label.toLowerCase().indexOf(needle) }))
    .filter((match) => match.at >= 0)
    .sort(
      (a, b) =>
        Number(a.at !== 0) - Number(b.at !== 0) ||
        (b.node.degree ?? 0) - (a.node.degree ?? 0) ||
        a.node.label.localeCompare(b.node.label),
    )
    .slice(0, limit)
    .map((match) => match.node);
}
