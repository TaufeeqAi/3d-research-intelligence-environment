import {
  AdditiveBlending,
  BufferAttribute,
  DynamicDrawUsage,
  InstancedBufferAttribute,
  InstancedBufferGeometry,
  Mesh,
  ShaderMaterial,
  Vector2,
} from "three";

import { unitHash } from "../random";
import type { SceneModel } from "./model";
import type { SceneRuntime } from "./runtime";
import { FLOW_FRAGMENT, FLOW_VERTEX } from "./shaders";

/** Opacity of a pulse on a structural edge, against 1 on a statement. */
const STRUCTURAL_ALPHA = 0.28;
/** Structural pulses drift; statements travel. */
const STRUCTURAL_SPEED = 0.55;
/** Pulses up to this many keep full brightness; more are dimmed so they never wash out. */
const FULL_BRIGHTNESS_PULSES = 1500;

/**
 * Brightness of each pulse for a given number of them: additive streaks pile up, so a dense
 * map dims each one (by the square root, keeping the total glow roughly level).
 */
export function pulseBrightness(count: number): number {
  return Math.min(1, Math.sqrt(FULL_BRIGHTNESS_PULSES / Math.max(1, count)));
}

export interface PulsePlan {
  /** Edge index of each pulse; an edge with several pulses appears several times. */
  edges: Uint32Array;
  /** 1 for a pulse on a structural edge. */
  structural: Uint8Array;
  /** 0 for an edge's first pulse, 1 for its second, and so on: spaces them along the edge. */
  lane: Uint8Array;
}

/**
 * Which edges carry pulses, within a budget. Every statement gets one before any gets a
 * second; then heavier statements (more evidence behind them) get a second and a third; then,
 * if anything is left, structural edges get one faint pulse each. A large graph therefore
 * spends its budget on what it states, not on its bookkeeping.
 */
export function planPulses(
  statements: Uint8Array,
  weights: Float32Array,
  budget: number,
): PulsePlan {
  const edges: number[] = [];
  const structural: number[] = [];
  const lane: number[] = [];
  const add = (edge: number, isStructural: boolean, k: number) => {
    edges.push(edge);
    structural.push(isStructural ? 1 : 0);
    lane.push(k);
  };
  const count = statements.length;
  for (let e = 0; e < count && edges.length < budget; e += 1) {
    if (statements[e]) add(e, false, 0);
  }
  for (const [threshold, k] of [
    [3, 1],
    [8, 2],
  ] as const) {
    for (let e = 0; e < count && edges.length < budget; e += 1) {
      if (statements[e] && weights[e]! >= threshold) add(e, false, k);
    }
  }
  for (let e = 0; e < count && edges.length < budget; e += 1) {
    if (!statements[e]) add(e, true, 0);
  }
  return {
    edges: Uint32Array.from(edges),
    structural: Uint8Array.from(structural),
    lane: Uint8Array.from(lane),
  };
}

/** World units per second of a pulse: heavier edges carry faster pulses. */
export function pulseSpeed(weight: number, jitter: number, structural: boolean): number {
  const heavy = 1 + Math.min(1, 0.22 * Math.log2(Math.max(1, weight)));
  return (2.6 + jitter * 1.6) * heavy * (structural ? STRUCTURAL_SPEED : 1);
}

/**
 * Pulses travelling along edges, from subject to object: a hot head with a short tail, so the
 * direction of every statement reads at a glance. Each pulse is one instance of a quad laid
 * along its edge on screen, and all motion happens in the vertex shader from one time uniform:
 * thousands of pulses cost one draw call and no per-frame work on the CPU.
 */
export class FlowRenderer {
  readonly object: Mesh;
  private readonly geometry = new InstancedBufferGeometry();
  private readonly material: ShaderMaterial;
  private readonly plan: PulsePlan;
  private readonly baseAlpha: Float32Array;
  private readonly starts: Float32Array;
  private readonly ends: Float32Array;
  private readonly params: Float32Array;
  private readonly startAttribute: InstancedBufferAttribute;
  private readonly endAttribute: InstancedBufferAttribute;
  private readonly paramAttribute: InstancedBufferAttribute;
  private positionsVersion = -1;
  private stateVersion = -1;

  constructor(
    private readonly model: SceneModel,
    budget: number,
  ) {
    this.plan = planPulses(model.statements, model.edgeWeights, budget);
    const count = this.plan.edges.length;
    this.starts = new Float32Array(count * 3);
    this.ends = new Float32Array(count * 3);
    this.params = new Float32Array(count * 4);
    this.baseAlpha = new Float32Array(count);
    const colors = new Float32Array(count * 3);
    const brightness = pulseBrightness(count);
    this.plan.edges.forEach((edge, k) => {
      const id = model.edgeIds[edge]!;
      const structural = this.plan.structural[k] === 1;
      const lane = this.plan.lane[k]!;
      const weight = model.edgeWeights[edge]!;
      // Pulses of one edge are spread evenly along it; edges start at different points.
      this.params[k * 4] = (unitHash(id, 11) + lane / 3) % 1;
      this.params[k * 4 + 1] = pulseSpeed(weight, unitHash(id, 12), structural);
      this.params[k * 4 + 2] = 0;
      this.params[k * 4 + 3] = structural
        ? 0.8
        : 1 + Math.min(0.6, Math.log2(Math.max(1, weight)) * 0.2);
      this.baseAlpha[k] = (structural ? STRUCTURAL_ALPHA : 1) * brightness;
      colors.set(model.edgeColors.subarray(edge * 3, edge * 3 + 3), k * 3);
    });

    // One quad: x runs from the tail (0) to the head (1), y across the pulse (-1..1).
    this.geometry.setAttribute(
      "position",
      new BufferAttribute(new Float32Array([0, -1, 0, 1, -1, 0, 1, 1, 0, 0, 1, 0]), 3),
    );
    this.geometry.setIndex([0, 1, 2, 0, 2, 3]);
    this.startAttribute = new InstancedBufferAttribute(this.starts, 3).setUsage(DynamicDrawUsage);
    this.endAttribute = new InstancedBufferAttribute(this.ends, 3).setUsage(DynamicDrawUsage);
    this.paramAttribute = new InstancedBufferAttribute(this.params, 4).setUsage(DynamicDrawUsage);
    this.geometry.setAttribute("aStart", this.startAttribute);
    this.geometry.setAttribute("aEnd", this.endAttribute);
    this.geometry.setAttribute("aParams", this.paramAttribute);
    this.geometry.setAttribute("aColor", new InstancedBufferAttribute(colors, 3));
    this.geometry.instanceCount = count;

    this.material = new ShaderMaterial({
      vertexShader: FLOW_VERTEX,
      fragmentShader: FLOW_FRAGMENT,
      uniforms: {
        uTime: { value: 0 },
        uPixelRatio: { value: 1 },
        uResolution: { value: new Vector2(1, 1) },
        // Half the width of a pulse, in CSS pixels.
        uWidth: { value: 1.7 },
      },
      transparent: true,
      depthWrite: false,
      blending: AdditiveBlending,
    });
    this.object = new Mesh(this.geometry, this.material);
    this.object.frustumCulled = false;
    this.object.renderOrder = 5;
    this.object.name = "flow";
  }

  get count(): number {
    return this.plan.edges.length;
  }

  /** `width` and `height` are the drawing buffer's, in device pixels. */
  tick(time: number, pixelRatio: number, width: number, height: number) {
    this.material.uniforms.uTime!.value = time;
    this.material.uniforms.uPixelRatio!.value = pixelRatio;
    (this.material.uniforms.uResolution!.value as Vector2).set(
      Math.max(1, width),
      Math.max(1, height),
    );
  }

  sync(runtime: SceneRuntime) {
    const { edgeSource, edgeTarget } = this.model;
    const { edges } = this.plan;
    if (runtime.positionsVersion !== this.positionsVersion) {
      this.positionsVersion = runtime.positionsVersion;
      const { positions } = runtime;
      edges.forEach((edge, k) => {
        const s = edgeSource[edge]! * 3;
        const t = edgeTarget[edge]! * 3;
        this.starts[k * 3] = positions[s]!;
        this.starts[k * 3 + 1] = positions[s + 1]!;
        this.starts[k * 3 + 2] = positions[s + 2]!;
        this.ends[k * 3] = positions[t]!;
        this.ends[k * 3 + 1] = positions[t + 1]!;
        this.ends[k * 3 + 2] = positions[t + 2]!;
      });
      this.startAttribute.needsUpdate = true;
      this.endAttribute.needsUpdate = true;
    }
    if (runtime.edgeStateVersion !== this.stateVersion) {
      this.stateVersion = runtime.edgeStateVersion;
      edges.forEach((edge, k) => {
        // Dimmed edges keep a trace of flow; lit ones carry it in full.
        const level = runtime.edgeLevel[edge]!;
        this.params[k * 4 + 2] =
          runtime.edgeVisible[edge]! * (level < 1 ? level * 0.5 : 1) * this.baseAlpha[k]!;
      });
      this.paramAttribute.needsUpdate = true;
    }
  }

  dispose() {
    this.geometry.dispose();
    this.material.dispose();
  }
}
