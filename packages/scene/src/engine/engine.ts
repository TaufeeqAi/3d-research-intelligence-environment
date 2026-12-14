import { Group, Matrix4, type Camera, type Vector3 } from "three";

import type { LayoutResult } from "../layout/common";
import type { SceneQuality } from "../types";
import { Backdrop } from "./backdrop";
import { EdgeRenderer } from "./edges";
import type { EmphasisTargets } from "./emphasis";
import { FlowRenderer } from "./flow";
import { GuideRenderer } from "./guides";
import { MarkerRenderer } from "./markers";
import type { SceneModel } from "./model";
import { NodeRenderer } from "./nodes";
import { pickEdge, pickNode, type Viewport } from "./picking";
import { SceneRuntime } from "./runtime";

export interface Appearance {
  quality: SceneQuality;
  highContrast: boolean;
  reducedMotion: boolean;
}

/** What each quality level spends. */
export const QUALITY_BUDGETS: Record<
  SceneQuality,
  { particles: number; stars: number; labels: number; postprocessing: boolean }
> = {
  high: { particles: 9000, stars: 6500, labels: 20, postprocessing: true },
  balanced: { particles: 4000, stars: 3500, labels: 14, postprocessing: true },
  low: { particles: 0, stars: 1800, labels: 10, postprocessing: false },
};

/**
 * The imperative core of the scene. React decides what to show; the engine owns the GPU
 * objects and moves them, so a frame never goes through React. All mutation of three.js
 * objects happens in here.
 */
export class SceneEngine {
  readonly root = new Group();
  readonly runtime = new SceneRuntime();
  private model: SceneModel | null = null;
  private backdrop: Backdrop | null = null;
  private guides: GuideRenderer | null = null;
  private nodes: NodeRenderer | null = null;
  private edges: EdgeRenderer | null = null;
  private flow: FlowRenderer | null = null;
  private markers: MarkerRenderer | null = null;
  private appearance: Appearance = { quality: "high", highContrast: false, reducedMotion: false };
  private lastGuides: LayoutResult["guides"] = [];
  private selected = -1;
  private hovered = -1;
  /** Animation clock: stands still under reduced motion, so nothing drifts or pulses. */
  private animationTime = 0;
  private readonly viewProjection = new Matrix4();

  /** (Re)creates what lives for the whole life of the canvas. Safe to call after dispose. */
  mount() {
    if (!this.backdrop) {
      this.backdrop = new Backdrop();
      this.root.add(this.backdrop.object);
    }
    if (!this.guides) {
      this.guides = new GuideRenderer();
      this.root.add(this.guides.object);
    }
    this.applyAppearance();
  }

  /** Starts drawing a new graph; `seed` gives the positions it appears at. */
  setModel(model: SceneModel, seed: Float32Array) {
    const previous = this.model;
    this.disposeGraph();
    this.model = model;
    this.runtime.reset(model, seed, previous);
    this.nodes = new NodeRenderer(model);
    this.edges = new EdgeRenderer(model);
    this.markers = new MarkerRenderer(model);
    this.root.add(this.edges.object, this.nodes.object, this.markers.object);
    this.selected = -1;
    this.hovered = -1;
    this.rebuildFlow();
    this.applyAppearance();
  }

  setLayout(result: LayoutResult, animate: boolean) {
    if (!this.model || result.positions.length !== this.model.nodeCount * 3) return;
    this.runtime.setLayout(result.positions, animate && !this.appearance.reducedMotion);
    this.lastGuides = result.guides;
    this.guides?.setGuides(result.guides, this.appearance.highContrast);
  }

  setEmphasis(targets: EmphasisTargets, animate: boolean) {
    this.runtime.setEmphasis(targets, animate && !this.appearance.reducedMotion);
  }

  setSelection(selected: number, hovered: number) {
    this.selected = selected;
    this.hovered = hovered;
    this.markers?.setTargets(selected, hovered);
  }

  setAppearance(appearance: Appearance) {
    const before = this.appearance;
    this.appearance = appearance;
    const flowChanged =
      before.quality !== appearance.quality ||
      before.highContrast !== appearance.highContrast ||
      before.reducedMotion !== appearance.reducedMotion;
    if (flowChanged) this.rebuildFlow();
    if (before.highContrast !== appearance.highContrast) {
      this.guides?.setGuides(this.lastGuides, appearance.highContrast);
    }
    this.applyAppearance();
  }

  private applyAppearance() {
    const { quality, highContrast, reducedMotion } = this.appearance;
    this.backdrop?.setStarCount(QUALITY_BUDGETS[quality].stars);
    // High contrast keeps the sky but quiets it, so nothing competes with the data.
    this.backdrop?.setIntensity(highContrast ? 0.45 : 1);
    this.nodes?.setHighContrast(highContrast);
    this.nodes?.setReducedMotion(reducedMotion);
    this.edges?.setHighContrast(highContrast);
  }

  private rebuildFlow() {
    if (this.flow) {
      this.root.remove(this.flow.object);
      this.flow.dispose();
      this.flow = null;
    }
    const { quality, highContrast, reducedMotion } = this.appearance;
    const budget = QUALITY_BUDGETS[quality].particles;
    if (!this.model || reducedMotion || highContrast || budget === 0) return;
    this.flow = new FlowRenderer(this.model, budget);
    if (this.flow.count === 0) {
      this.flow.dispose();
      this.flow = null;
      return;
    }
    this.root.add(this.flow.object);
  }

  /**
   * Advances animations and uploads what changed. Called once per frame; `width` and `height`
   * are the canvas size in CSS pixels.
   */
  frame(delta: number, camera: Camera, pixelRatio: number, width = 1, height = 1) {
    if (!this.appearance.reducedMotion) this.animationTime += Math.min(delta, 0.1);
    const time = this.animationTime;
    this.runtime.step(delta);
    this.backdrop?.tick(time, camera, pixelRatio);
    this.guides?.tick(time);
    this.nodes?.sync(this.runtime);
    this.nodes?.tick(time);
    this.edges?.sync(this.runtime);
    this.flow?.sync(this.runtime);
    this.flow?.tick(time, pixelRatio, width * pixelRatio, height * pixelRatio);
    this.markers?.sync(this.runtime);
    this.markers?.tick(time);
  }

  pickNode(camera: Camera, viewport: Viewport, x: number, y: number): number {
    if (!this.model) return -1;
    this.viewProjection.multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse);
    const scale = camera.projectionMatrix.elements[5] ?? 1;
    return pickNode(this.model, this.runtime, this.viewProjection, scale, viewport, x, y);
  }

  pickEdge(camera: Camera, viewport: Viewport, x: number, y: number): number {
    if (!this.model) return -1;
    this.viewProjection.multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse);
    return pickEdge(this.model, this.runtime, this.viewProjection, viewport, x, y);
  }

  /** Writes the current position of a node into `out`; false if there is no such node. */
  nodePosition(index: number, out: Vector3): boolean {
    const { positions } = this.runtime;
    if (index < 0 || index * 3 + 2 >= positions.length) return false;
    out.set(positions[index * 3]!, positions[index * 3 + 1]!, positions[index * 3 + 2]!);
    return true;
  }

  /** Visible nodes one edge away from a node, for framing it in its context. */
  visibleNeighbours(index: number): number[] {
    const model = this.model;
    if (!model || index < 0 || index >= model.nodeCount) return [];
    const result: number[] = [];
    for (let k = model.incidentOffsets[index]!; k < model.incidentOffsets[index + 1]!; k += 1) {
      const edge = model.incident[k]!;
      const other =
        model.edgeSource[edge] === index ? model.edgeTarget[edge]! : model.edgeSource[edge]!;
      if ((this.runtime.nodeVisible[other] ?? 0) > 0.5) result.push(other);
    }
    return result;
  }

  /** Current positions of every node, x y z in turn. */
  get positions(): Float32Array {
    return this.runtime.positions;
  }

  nodeRadius(index: number): number {
    return this.model?.radii[index] ?? 1;
  }

  /** Current look of a node: visibility times dimming, for labels to follow. */
  nodeOpacity(index: number): number {
    return (this.runtime.nodeVisible[index] ?? 0) * (this.runtime.nodeLevel[index] ?? 0);
  }

  get selectedIndex(): number {
    return this.selected;
  }

  get hoveredIndex(): number {
    return this.hovered;
  }

  private disposeGraph() {
    for (const part of [this.nodes, this.edges, this.markers, this.flow]) {
      if (!part) continue;
      this.root.remove(part.object);
      part.dispose();
    }
    this.nodes = null;
    this.edges = null;
    this.markers = null;
    this.flow = null;
  }

  dispose() {
    this.disposeGraph();
    this.model = null;
    if (this.backdrop) {
      this.root.remove(this.backdrop.object);
      this.backdrop.dispose();
      this.backdrop = null;
    }
    if (this.guides) {
      this.root.remove(this.guides.object);
      this.guides.dispose();
      this.guides = null;
    }
  }
}
