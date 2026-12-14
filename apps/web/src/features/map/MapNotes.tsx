import type { SemanticLayout } from "@research/api-client";
import { cn } from "@research/ui";
import { Info, Layers, TriangleAlert, X } from "lucide-react";
import type { ReactNode } from "react";

import { formatCount } from "../../lib/format";
import { useStats, type StatsStore } from "./hooks";
import { HudPanel, Readout } from "./hud";

/** A short note on the canvas: what the view is showing and what it does not mean. */
export function MapNote({
  tone = "info",
  children,
  onDismiss,
}: {
  tone?: "info" | "warning";
  children: ReactNode;
  onDismiss?: () => void;
}) {
  const Icon = tone === "warning" ? TriangleAlert : Info;
  return (
    <HudPanel
      role={tone === "warning" ? "alert" : "note"}
      className={cn(
        "pointer-events-auto flex max-w-xl items-start gap-2.5 px-3.5 py-2.5 text-[0.8125rem] leading-relaxed",
        tone === "warning" ? "text-[#ffe2b3]" : "text-[#d6deec]",
      )}
    >
      <Icon
        aria-hidden="true"
        className={cn(
          "mt-0.5 size-4 shrink-0",
          tone === "warning" ? "text-[#f5c26b]" : "text-[#7dd3fc]",
        )}
      />
      <div className="min-w-0 flex-1">{children}</div>
      {onDismiss ? (
        <button
          type="button"
          onClick={onDismiss}
          aria-label="Dismiss"
          className="-mr-1 inline-flex size-6 shrink-0 items-center justify-center rounded text-[#9aa6bd] hover:bg-white/[0.06] hover:text-[#e8eef9]"
        >
          <X aria-hidden="true" className="size-3.5" />
        </button>
      ) : null}
    </HudPanel>
  );
}

const BASIS_CAPTION: Record<SemanticLayout["basis"], string> = {
  lexical: "Positions reflect shared words (feature-hashing embedder), not meaning.",
  embedding: "Nearness reflects text-embedding similarity, not a scientific finding.",
};

/**
 * What the semantic map's positions are made of. Always shown with the view: two papers close
 * together share words (or an embedding direction), which is a reason to look, not a result.
 */
export function SemanticCaption({ layout }: { layout: SemanticLayout }) {
  const variance = layout.explained_variance.reduce((sum, value) => sum + value, 0);
  return (
    <MapNote>
      <p className="m-0 font-medium text-[#e8eef9]">{BASIS_CAPTION[layout.basis]}</p>
      <p className="m-0 text-[0.75rem] text-[#9aa6bd]">
        {formatCount(layout.points.length)} of {formatCount(layout.papers_total)} papers placed by a
        principal-component projection of their text vectors ({layout.embedder}); the three axes
        keep {Math.round(variance * 100)}% of the variation (
        {layout.explained_variance.map((value) => `${Math.round(value * 100)}%`).join(", ")}).
        Entities sit among the papers that mention them.
      </p>
    </MapNote>
  );
}

/** Frame rate and quality, about once a second, without re-rendering the page around it. */
export function StatsReadout({
  store,
  build,
  nodes,
  edges,
}: {
  store: StatsStore;
  build: number | null;
  nodes: { shown: number; total: number };
  edges: { shown: number; total: number };
}) {
  const stats = useStats(store);
  return (
    <HudPanel className="pointer-events-auto flex flex-wrap items-center gap-x-4 gap-y-1 px-3 py-1.5">
      <Layers aria-hidden="true" className="size-3.5 text-[#7dd3fc]" />
      {build !== null ? <Readout label="Build" value={build} /> : null}
      <Readout
        label="Nodes"
        value={
          nodes.shown === nodes.total
            ? formatCount(nodes.total)
            : `${formatCount(nodes.shown)}/${formatCount(nodes.total)}`
        }
      />
      <Readout
        label="Links"
        value={
          edges.shown === edges.total
            ? formatCount(edges.total)
            : `${formatCount(edges.shown)}/${formatCount(edges.total)}`
        }
      />
      {stats ? (
        <>
          <Readout label="FPS" value={stats.fps} />
          <Readout label="Quality" value={stats.quality} className="hidden sm:inline-flex" />
        </>
      ) : null}
    </HudPanel>
  );
}
