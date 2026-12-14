import type { GraphSceneNode } from "@research/api-client";

import { paths } from "../../routes";

/** Where a node of the map opens in the app, and what the link says; null when nowhere. */
export function nodeLink(
  workspaceId: string,
  node: GraphSceneNode,
): { to: string; label: string } | null {
  if (node.node_type === "paper") {
    return { to: paths.paper(workspaceId, node.canonical_id), label: "Open paper" };
  }
  if (node.node_type === "entity") {
    return { to: paths.entity(workspaceId, node.canonical_id), label: "Open entity" };
  }
  if (node.node_type === "paper_version") {
    return { to: paths.reader(workspaceId, node.canonical_id), label: "Open in reader" };
  }
  // Experiments, results and claims are read on their paper's page.
  if (node.paper_id) return { to: paths.paper(workspaceId, node.paper_id), label: "Open paper" };
  return null;
}
