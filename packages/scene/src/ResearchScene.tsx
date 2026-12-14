import { Canvas } from "@react-three/fiber";
import {
  useCallback,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
  type Ref,
} from "react";

import type { EmphasisInput } from "./engine/emphasis";
import { buildSceneModel } from "./engine/model";
import { seedLayout } from "./layout/galaxy";
import type { LayoutJob } from "./layout/protocol";
import { useLayout } from "./layout/useLayout";
import type { CameraCommands, Framing } from "./render/CameraRig";
import { SceneContents } from "./render/SceneContents";
import { SCENE_SURFACE } from "./styles";
import type { ResearchSceneProps, SceneHandle, SceneQuality } from "./types";

/** Device pixel ratio range per quality level: the biggest lever on fill-rate cost. */
const DPR: Record<SceneQuality, number | [number, number]> = {
  high: [1, 2],
  balanced: [1, 1.5],
  low: 1,
};

const STEP_DOWN: Record<SceneQuality, SceneQuality> = {
  high: "balanced",
  balanced: "low",
  low: "low",
};

/**
 * The research map. Renders a graph DTO in 3D (or flat, from above), animates between layouts
 * and reports what the user points at. It holds no scientific state: selection, filters and
 * focus belong to the caller, and every id it reports names a node or edge the caller gave it.
 */
export function ResearchScene({
  graph,
  layout: mode,
  dimensions = 3,
  anchors = null,
  focusNodeId = null,
  visibleNodeIds = null,
  visibleEdgeIds = null,
  selectedNodeId = null,
  selectedEdgeId = null,
  highlight = null,
  onSelectNode,
  onSelectEdge,
  onHoverNode,
  onLayoutState,
  onStats,
  reducedMotion = false,
  highContrast = false,
  quality = "auto",
  viewInsets = null,
  ariaLabel,
  className,
  ref,
}: ResearchSceneProps & { ref?: Ref<SceneHandle> }) {
  const model = useMemo(() => buildSceneModel(graph), [graph]);
  const seed = useMemo(() => seedLayout(model.layoutGraph), [model]);

  // Only the inputs the current layout reads: a new focus re-centres the relations view, new
  // anchors redraw the semantic map, and neither disturbs the other views.
  const focus = mode === "relations" ? (focusNodeId ?? selectedNodeId) : null;
  const layoutAnchors = mode === "semantic" ? anchors : null;
  const job = useMemo<LayoutJob>(
    () => ({
      mode,
      graph: model.layoutGraph,
      options: { dimensions, focusId: focus, anchors: layoutAnchors, seed: 7 },
    }),
    [mode, model, dimensions, focus, layoutAnchors],
  );
  const status = useLayout(job);

  useEffect(() => {
    onLayoutState?.(status.state);
  }, [status.state, onLayoutState]);

  // A finished layout is only shown on the graph it was computed for.
  const settled = status.settled?.job.graph === model.layoutGraph ? status.settled : null;
  const layoutResult = settled?.outcome.result ?? null;
  const framing = useMemo<Framing | null>(
    () =>
      settled
        ? {
            radius: settled.outcome.result.framing,
            breadth: settled.outcome.result.breadth,
            mode: settled.job.mode,
            dimensions: settled.job.options.dimensions ?? 3,
          }
        : null,
    [settled],
  );

  const emphasis = useMemo<EmphasisInput>(
    () => ({ visibleNodeIds, visibleEdgeIds, selectedNodeId, selectedEdgeId, highlight }),
    [visibleNodeIds, visibleEdgeIds, selectedNodeId, selectedEdgeId, highlight],
  );

  const [autoQuality, setAutoQuality] = useState<SceneQuality>("high");
  const effectiveQuality = quality === "auto" ? autoQuality : quality;
  const onDecline = useCallback(() => setAutoQuality((current) => STEP_DOWN[current]), []);

  const [contextLost, setContextLost] = useState(false);
  const commandsRef = useRef<CameraCommands | null>(null);

  useImperativeHandle(
    ref,
    () => ({
      flyTo: (nodeId: string) => {
        const index = model.index.get(nodeId);
        if (index !== undefined) commandsRef.current?.flyTo(index);
      },
      resetView: () => commandsRef.current?.resetView(),
      zoom: (step: number) => commandsRef.current?.zoom(step),
    }),
    [model],
  );

  return (
    <div
      className={className}
      style={{
        position: "relative",
        width: "100%",
        height: "100%",
        minHeight: 0,
        overflow: "hidden",
        background: SCENE_SURFACE.background,
      }}
    >
      <Canvas
        role="img"
        aria-label={ariaLabel}
        dpr={DPR[effectiveQuality]}
        camera={{ fov: 50, near: 0.1, far: 12000, position: [0, 40, 140] }}
        gl={{ antialias: false, alpha: false, stencil: false, powerPreference: "high-performance" }}
        style={{ display: "block", width: "100%", height: "100%" }}
        onCreated={({ gl }) => gl.setClearColor(SCENE_SURFACE.background, 1)}
      >
        <SceneContents
          model={model}
          seed={seed}
          layout={layoutResult}
          framing={framing}
          dimensions={dimensions}
          emphasis={emphasis}
          quality={effectiveQuality}
          autoQuality={quality === "auto" && effectiveQuality !== "low"}
          highContrast={highContrast}
          reducedMotion={reducedMotion}
          viewInsets={viewInsets}
          commandsRef={commandsRef}
          onSelectNode={onSelectNode}
          onSelectEdge={onSelectEdge}
          onHoverNode={onHoverNode}
          onStats={onStats}
          onDecline={onDecline}
          onContextLost={setContextLost}
        />
      </Canvas>
      {contextLost ? (
        <div
          role="status"
          style={{
            position: "absolute",
            inset: 0,
            display: "grid",
            placeItems: "center",
            color: SCENE_SURFACE.text,
            font: "500 0.875rem/1.4 system-ui, sans-serif",
            background: "rgba(6, 9, 18, 0.72)",
          }}
        >
          The graphics context was lost. Restoring the map…
        </div>
      ) : null}
    </div>
  );
}
