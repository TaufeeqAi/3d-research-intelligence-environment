import type { SceneNode } from "@research/scene";
import { Route, X } from "lucide-react";

import { predicateLabel } from "../../lib/format";
import { HudLabel } from "./hud";
import { KindGlyph } from "./KindGlyph";
import type { MapGraph } from "./model";
import { NodeSearch } from "./NodeSearch";
import type { MapPath } from "./pathfinding";

/**
 * The shortest chain of links from the selected node to another, over what the map shows. The
 * map lights the chain; each step here opens the link and its evidence.
 */
export function PathFinder({
  graph,
  targetId,
  path,
  candidates,
  onTarget,
  onSelectNode,
  onSelectEdge,
}: {
  graph: MapGraph;
  targetId: string | null;
  path: MapPath | null;
  candidates: readonly SceneNode[];
  onTarget: (targetId: string | null) => void;
  onSelectNode: (nodeId: string) => void;
  onSelectEdge: (edgeId: string) => void;
}) {
  const target = targetId ? graph.sceneNodes.get(targetId) : undefined;
  return (
    <div className="grid gap-2">
      <HudLabel className="flex items-center gap-1.5">
        <Route aria-hidden="true" className="size-3" />
        Path to another node
      </HudLabel>
      {target ? (
        <div className="grid gap-2">
          <p className="m-0 flex items-center gap-2 text-[0.8125rem] text-[#e8eef9]">
            <KindGlyph kind={target.kind} />
            <span className="min-w-0 flex-1 truncate font-medium">{target.label}</span>
            <button
              type="button"
              onClick={() => onTarget(null)}
              aria-label="Clear the path"
              className="inline-flex size-6 items-center justify-center rounded text-[#9aa6bd] hover:bg-white/[0.06] hover:text-[#e8eef9]"
            >
              <X aria-hidden="true" className="size-3.5" />
            </button>
          </p>
          {path ? (
            <ol
              aria-label={`Path of ${path.edgeIds.length} links`}
              className="m-0 grid list-none gap-0.5 border-l border-[#7dd3fc]/30 p-0 pl-3"
            >
              {path.nodeIds.map((nodeId, index) => {
                const node = graph.sceneNodes.get(nodeId);
                const edgeId = path.edgeIds[index];
                const edge = edgeId ? graph.edges.get(edgeId) : undefined;
                return (
                  <li key={nodeId} className="grid gap-0.5">
                    <button
                      type="button"
                      onClick={() => onSelectNode(nodeId)}
                      className="inline-flex min-w-0 items-center gap-1.5 text-left text-[0.8125rem] text-[#e8eef9] hover:text-[#7dd3fc]"
                    >
                      {node ? <KindGlyph kind={node.kind} /> : null}
                      <span className="min-w-0 truncate">{node?.label ?? nodeId}</span>
                    </button>
                    {edge ? (
                      <button
                        type="button"
                        onClick={() => onSelectEdge(edge.id)}
                        className="justify-self-start py-0.5 pl-5 text-[0.75rem] text-[#7dd3fc] hover:underline"
                      >
                        {edge.source === nodeId ? "↓" : "↑"} {predicateLabel(edge.predicate)}
                      </button>
                    ) : null}
                  </li>
                );
              })}
            </ol>
          ) : (
            <p className="m-0 text-[0.8125rem] text-[#9aa6bd]">
              No path in the loaded map. Loosen the filters, or load more of the graph.
            </p>
          )}
        </div>
      ) : (
        <NodeSearch
          nodes={candidates}
          label="Find a path to"
          placeholder="Find a path to…"
          onPick={(node) => onTarget(node.id)}
        />
      )}
    </div>
  );
}
