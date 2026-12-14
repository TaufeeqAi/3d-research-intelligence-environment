import { PerformanceMonitor } from "@react-three/drei";
import { useFrame, useThree } from "@react-three/fiber";
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type RefObject } from "react";

import { computeEmphasis, pickLabels, type EmphasisInput } from "../engine/emphasis";
import { QUALITY_BUDGETS, SceneEngine } from "../engine/engine";
import { rankByDegree, type SceneModel } from "../engine/model";
import type { LayoutResult } from "../layout/common";
import { kindStyle } from "../styles";
import type { SceneInsets, SceneQuality, SceneStats } from "../types";
import { CameraRig, type CameraCommands, type Framing } from "./CameraRig";
import { Effects } from "./Effects";
import { GuideLabels, NodeLabels, type LabelItem } from "./Labels";
import { RendererProbe } from "./probe";

/** Movement, in CSS pixels, beyond which a press is a drag and not a click. */
const CLICK_SLOP = 5;

export interface SceneContentsProps {
  model: SceneModel;
  /** Where nodes start before their first layout arrives. */
  seed: LayoutResult;
  /** The layout to show; null while the first one is computing. */
  layout: LayoutResult | null;
  framing: Framing | null;
  dimensions: 2 | 3;
  emphasis: EmphasisInput;
  quality: SceneQuality;
  autoQuality: boolean;
  highContrast: boolean;
  reducedMotion: boolean;
  viewInsets: SceneInsets | null;
  commandsRef: RefObject<CameraCommands | null>;
  onSelectNode?: (nodeId: string | null) => void;
  onSelectEdge?: (edgeId: string | null) => void;
  onHoverNode?: (nodeId: string | null) => void;
  onStats?: (stats: SceneStats) => void;
  onDecline: () => void;
  onContextLost: (lost: boolean) => void;
}

function describe(model: SceneModel, index: number): string {
  const parts = [kindStyle(model.kinds[index]!).label];
  const year = model.years[index];
  if (year != null) parts.push(String(year));
  const degree = Math.round(model.degrees[index]!);
  parts.push(degree === 1 ? "1 link" : `${degree} links`);
  return parts.join(" · ");
}

/**
 * Everything inside the canvas. React passes intentions down (what to show, what is selected);
 * the engine turns them into GPU state and animates it frame by frame.
 */
export function SceneContents(props: SceneContentsProps) {
  const {
    model,
    seed,
    layout,
    framing,
    dimensions,
    emphasis,
    quality,
    autoQuality,
    highContrast,
    reducedMotion,
    viewInsets,
    commandsRef,
    onSelectNode,
    onSelectEdge,
    onHoverNode,
    onStats,
    onDecline,
    onContextLost,
  } = props;
  const gl = useThree((state) => state.gl);
  const get = useThree((state) => state.get);
  const engine = useMemo(() => new SceneEngine(), []);
  const probe = useMemo(() => new RendererProbe(), []);
  // The hovered node of the model it was picked in: a new model (filters do not make one, a
  // new graph does) leaves no hover behind on whatever node now has the same index.
  const [hovered, setHovered] = useState<{ model: SceneModel; index: number } | null>(null);
  // The latest callbacks, read by the pointer listeners, so a caller re-rendering with new
  // functions does not tear down and rebuild the listeners (and lose track of the hover).
  const callbacks = useRef({ onSelectNode, onSelectEdge, onHoverNode });
  useLayoutEffect(() => {
    callbacks.current = { onSelectNode, onSelectEdge, onHoverNode };
  }, [onSelectNode, onSelectEdge, onHoverNode]);

  // Order matters: mount before the graph, the graph before its layout and emphasis.
  useEffect(() => {
    engine.mount();
    return () => engine.dispose();
  }, [engine]);

  useEffect(() => {
    engine.setModel(model, seed.positions);
  }, [engine, model, seed]);

  useEffect(() => {
    if (layout) engine.setLayout(layout, true);
  }, [engine, layout, model]);

  const targets = useMemo(() => computeEmphasis(model, emphasis), [model, emphasis]);
  useEffect(() => {
    engine.setEmphasis(targets, true);
  }, [engine, targets, model]);

  const selectedIndex =
    emphasis.selectedNodeId != null ? (model.index.get(emphasis.selectedNodeId) ?? -1) : -1;
  const hoveredIndex = hovered?.model === model ? hovered.index : -1;
  useEffect(() => {
    engine.setSelection(selectedIndex, hoveredIndex);
  }, [engine, selectedIndex, hoveredIndex, model]);

  useEffect(() => {
    engine.setAppearance({ quality, highContrast, reducedMotion });
  }, [engine, quality, highContrast, reducedMotion, model]);

  useFrame((state, delta) => {
    engine.frame(delta, state.camera, state.viewport.dpr, state.size.width, state.size.height);
  }, -2);

  // Statistics: read at the start of each frame, about the frame before.
  useEffect(() => {
    probe.attach(gl);
    return () => probe.detach(gl);
  }, [gl, probe]);
  useFrame((_, delta) => {
    const report = probe.frame(gl, delta);
    if (report && onStats) {
      onStats({
        fps: report.fps,
        drawCalls: report.drawCalls,
        nodes: targets.visibleNodes,
        edges: targets.visibleEdges,
        quality,
      });
    }
  }, -1);

  // A lost graphics context (driver reset, GPU switch) is announced and waited out; three.js
  // restores its resources when the context comes back.
  useEffect(() => {
    const canvas = gl.domElement;
    const lost = (event: Event) => {
      event.preventDefault();
      onContextLost(true);
    };
    const restored = () => onContextLost(false);
    canvas.addEventListener("webglcontextlost", lost);
    canvas.addEventListener("webglcontextrestored", restored);
    return () => {
      canvas.removeEventListener("webglcontextlost", lost);
      canvas.removeEventListener("webglcontextrestored", restored);
    };
  }, [gl, onContextLost]);

  // Picking happens in screen space against the drawn nodes (see engine/picking.ts); hover is
  // throttled to one pick per animation frame.
  useEffect(() => {
    const canvas = gl.domElement;
    let frame = 0;
    let pointer: { x: number; y: number } | null = null;
    let press: { x: number; y: number } | null = null;
    let current = -1;

    const local = (event: MouseEvent) => {
      const rect = canvas.getBoundingClientRect();
      return {
        x: event.clientX - rect.left,
        y: event.clientY - rect.top,
        viewport: { width: rect.width, height: rect.height },
      };
    };
    const setHover = (index: number) => {
      if (index === current) return;
      current = index;
      setHovered({ model, index });
      canvas.style.setProperty("cursor", index >= 0 ? "pointer" : "");
      callbacks.current.onHoverNode?.(index >= 0 ? model.ids[index]! : null);
    };
    const hover = () => {
      frame = 0;
      if (!pointer) return;
      const rect = canvas.getBoundingClientRect();
      const viewport = { width: rect.width, height: rect.height };
      setHover(engine.pickNode(get().camera, viewport, pointer.x, pointer.y));
    };
    const move = (event: PointerEvent) => {
      const { x, y } = local(event);
      pointer = { x, y };
      if (!frame) frame = requestAnimationFrame(hover);
    };
    const leave = () => {
      pointer = null;
      setHover(-1);
    };
    const down = (event: PointerEvent) => {
      if (event.button !== 0) return;
      const { x, y } = local(event);
      press = { x, y };
    };
    const up = (event: PointerEvent) => {
      if (event.button !== 0 || !press) return;
      const { x, y, viewport } = local(event);
      const dragged = Math.hypot(x - press.x, y - press.y) > CLICK_SLOP;
      press = null;
      if (dragged) return;
      const camera = get().camera;
      const node = engine.pickNode(camera, viewport, x, y);
      const select = callbacks.current;
      if (node >= 0) {
        select.onSelectNode?.(model.ids[node]!);
        return;
      }
      const edge = engine.pickEdge(camera, viewport, x, y);
      if (edge >= 0) {
        select.onSelectEdge?.(model.edgeIds[edge]!);
        return;
      }
      select.onSelectNode?.(null);
      select.onSelectEdge?.(null);
    };
    const double = (event: MouseEvent) => {
      const { x, y, viewport } = local(event);
      const node = engine.pickNode(get().camera, viewport, x, y);
      if (node >= 0) commandsRef.current?.flyTo(node);
    };

    canvas.addEventListener("pointermove", move);
    canvas.addEventListener("pointerleave", leave);
    canvas.addEventListener("pointerdown", down);
    canvas.addEventListener("pointerup", up);
    canvas.addEventListener("dblclick", double);
    return () => {
      if (frame) cancelAnimationFrame(frame);
      canvas.removeEventListener("pointermove", move);
      canvas.removeEventListener("pointerleave", leave);
      canvas.removeEventListener("pointerdown", down);
      canvas.removeEventListener("pointerup", up);
      canvas.removeEventListener("dblclick", double);
      canvas.style.removeProperty("cursor");
      // The hover belonged to this model; tell the caller it has ended.
      if (current >= 0) callbacks.current.onHoverNode?.(null);
    };
  }, [commandsRef, engine, get, gl, model]);

  const ranking = useMemo(() => rankByDegree(model), [model]);
  const highlighted = useMemo(() => {
    const ids = emphasis.highlight?.nodeIds;
    if (!ids) return [];
    const list: number[] = [];
    for (const id of ids) {
      const index = model.index.get(id);
      if (index !== undefined) list.push(index);
    }
    return list;
  }, [model, emphasis.highlight]);

  const labels = useMemo<LabelItem[]>(() => {
    const chosen = pickLabels({
      emphasis: targets,
      ranking,
      selected: selectedIndex,
      hovered: hoveredIndex,
      highlighted,
      limit: QUALITY_BUDGETS[quality].labels,
    });
    return chosen.map((index) => ({
      index,
      id: model.ids[index]!,
      text: model.labels[index]!,
      detail: index === selectedIndex || index === hoveredIndex ? describe(model, index) : null,
      primary: index === selectedIndex,
    }));
  }, [targets, ranking, selectedIndex, hoveredIndex, highlighted, quality, model]);

  const postprocessing = QUALITY_BUDGETS[quality].postprocessing && !highContrast;

  return (
    <>
      <primitive object={engine.root} />
      <CameraRig
        engine={engine}
        framing={framing}
        dimensions={dimensions}
        reducedMotion={reducedMotion}
        viewInsets={viewInsets}
        commandsRef={commandsRef}
      />
      <NodeLabels
        engine={engine}
        items={labels}
        highContrast={highContrast}
        reducedMotion={reducedMotion}
      />
      {layout ? <GuideLabels guides={layout.guides} highContrast={highContrast} /> : null}
      {postprocessing ? <Effects quality={quality} /> : null}
      {autoQuality ? (
        <PerformanceMonitor
          flipflops={3}
          bounds={(refresh) => (refresh > 90 ? [50, 90] : [38, 58])}
          onDecline={onDecline}
        />
      ) : null}
    </>
  );
}
