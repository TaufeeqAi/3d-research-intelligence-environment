import {
  AdditiveBlending,
  Group,
  InstancedInterleavedBuffer,
  InterleavedBufferAttribute,
  NormalBlending,
} from "three";
import { LineMaterial } from "three/examples/jsm/lines/LineMaterial.js";
import { LineSegments2 } from "three/examples/jsm/lines/LineSegments2.js";
import { LineSegmentsGeometry } from "three/examples/jsm/lines/LineSegmentsGeometry.js";

import { EDGE_TREATMENTS, treatmentStyle, type EdgeTreatment } from "../styles";
import type { SceneModel } from "./model";
import type { SceneRuntime } from "./runtime";

interface TreatmentBatch {
  treatment: EdgeTreatment;
  edges: Uint32Array;
  geometry: LineSegmentsGeometry;
  material: LineMaterial;
  line: LineSegments2;
  positions: Float32Array;
  colors: Float32Array;
  distances: Float32Array;
  positionBuffer: InstancedInterleavedBuffer;
  colorBuffer: InstancedInterleavedBuffer;
  distanceBuffer: InstancedInterleavedBuffer;
}

/** Below this, an edge counts as hidden and is collapsed to a point (and so never drawn). */
const HIDDEN = 0.02;

/**
 * Overall edge brightness: many overlapping additive lines would otherwise burn into a white
 * fog, so dense graphs get dimmer lines.
 */
export function edgeGain(edgeCount: number): number {
  return Math.min(0.85, Math.max(0.26, 1.7 / Math.log2(2 + edgeCount / 150)));
}

/**
 * Draws edges as screen-space thick lines, one batch per review treatment (solid, dashed,
 * tinted), so the line pattern carries review state without a draw call per edge. Each segment
 * fades from a dimmer source end to a brighter target end, a quiet cue of direction.
 */
export class EdgeRenderer {
  readonly object = new Group();
  private batches: TreatmentBatch[] = [];
  private positionsVersion = -1;
  private stateVersion = -1;
  private settledVersion = -1;
  private highContrast = false;
  private readonly gain: number;
  /** Edge length that counts as "long": a few times the typical spacing of linked nodes. */
  private readonly reference = 14;

  constructor(private readonly model: SceneModel) {
    this.object.name = "edges";
    this.gain = edgeGain(model.edgeCount);
    const byTreatment = new Map<EdgeTreatment, number[]>();
    for (let e = 0; e < model.edgeCount; e += 1) {
      const treatment = model.treatments[e]!;
      let list = byTreatment.get(treatment);
      if (!list) {
        list = [];
        byTreatment.set(treatment, list);
      }
      list.push(e);
    }
    // Structural lines first, disputed last: the most important lines are drawn on top.
    for (const treatment of EDGE_TREATMENTS) {
      const list = byTreatment.get(treatment);
      if (!list || list.length === 0) continue;
      this.batches.push(this.createBatch(treatment, Uint32Array.from(list)));
    }
    this.applyStyle();
  }

  private createBatch(treatment: EdgeTreatment, edges: Uint32Array): TreatmentBatch {
    const count = edges.length;
    const positions = new Float32Array(count * 6);
    const colors = new Float32Array(count * 6);
    const distances = new Float32Array(count * 2);
    const geometry = new LineSegmentsGeometry();
    // Attributes are set up by hand around our own arrays, so updates write in place instead
    // of allocating new buffers every frame of an animation.
    const positionBuffer = new InstancedInterleavedBuffer(positions, 6, 1);
    const colorBuffer = new InstancedInterleavedBuffer(colors, 6, 1);
    const distanceBuffer = new InstancedInterleavedBuffer(distances, 2, 1);
    geometry.setAttribute("instanceStart", new InterleavedBufferAttribute(positionBuffer, 3, 0));
    geometry.setAttribute("instanceEnd", new InterleavedBufferAttribute(positionBuffer, 3, 3));
    geometry.setAttribute("instanceColorStart", new InterleavedBufferAttribute(colorBuffer, 3, 0));
    geometry.setAttribute("instanceColorEnd", new InterleavedBufferAttribute(colorBuffer, 3, 3));
    geometry.setAttribute(
      "instanceDistanceStart",
      new InterleavedBufferAttribute(distanceBuffer, 1, 0),
    );
    geometry.setAttribute(
      "instanceDistanceEnd",
      new InterleavedBufferAttribute(distanceBuffer, 1, 1),
    );
    geometry.instanceCount = count;

    const style = treatmentStyle(treatment);
    const material = new LineMaterial({
      vertexColors: true,
      transparent: true,
      depthWrite: false,
      worldUnits: false,
      linewidth: style.width,
      dashed: style.dash !== null,
      dashSize: style.dash?.[0] ?? 1,
      gapSize: style.dash?.[1] ?? 0,
    });
    const line = new LineSegments2(geometry, material);
    line.frustumCulled = false;
    line.name = `edges:${treatment}`;
    this.object.add(line);
    return {
      treatment,
      edges,
      geometry,
      material,
      line,
      positions,
      colors,
      distances,
      positionBuffer,
      colorBuffer,
      distanceBuffer,
    };
  }

  setHighContrast(enabled: boolean) {
    if (enabled === this.highContrast) return;
    this.highContrast = enabled;
    this.applyStyle();
    // Colours depend on the gain, which high contrast lifts.
    this.stateVersion = -1;
  }

  private applyStyle() {
    for (const batch of this.batches) {
      const style = treatmentStyle(batch.treatment);
      batch.material.linewidth = style.width * (this.highContrast ? 1.7 : 1);
      // Additive lines glow where they cross; high contrast wants plain, opaque strokes.
      batch.material.blending = this.highContrast ? NormalBlending : AdditiveBlending;
      batch.material.needsUpdate = true;
    }
  }

  sync(runtime: SceneRuntime) {
    const moved = runtime.positionsVersion !== this.positionsVersion;
    const restyled = runtime.edgeStateVersion !== this.stateVersion;
    const settled = runtime.settledVersion !== this.settledVersion;
    if (!moved && !restyled && !settled) return;
    this.positionsVersion = runtime.positionsVersion;
    this.stateVersion = runtime.edgeStateVersion;
    this.settledVersion = runtime.settledVersion;

    const { positions } = runtime;
    const { edgeSource, edgeTarget, edgeColors } = this.model;
    // High contrast keeps every edge at full strength: legibility over atmosphere.
    const gain = this.highContrast ? 1 : this.gain;
    for (const batch of this.batches) {
      batch.edges.forEach((edge, k) => {
        const visible = runtime.edgeVisible[edge]!;
        const s = edgeSource[edge]! * 3;
        const t = edgeTarget[edge]! * 3;
        const o = k * 6;
        if (moved || restyled) {
          const sx = positions[s]!;
          const sy = positions[s + 1]!;
          const sz = positions[s + 2]!;
          batch.positions[o] = sx;
          batch.positions[o + 1] = sy;
          batch.positions[o + 2] = sz;
          if (visible < HIDDEN) {
            batch.positions[o + 3] = sx;
            batch.positions[o + 4] = sy;
            batch.positions[o + 5] = sz;
          } else {
            batch.positions[o + 3] = positions[t]!;
            batch.positions[o + 4] = positions[t + 1]!;
            batch.positions[o + 5] = positions[t + 2]!;
          }
        }
        if (restyled || moved) {
          // Long edges are drawn fainter: they cross the most other lines, and at full
          // strength they would veil the clusters they connect.
          const dx = positions[t]! - positions[s]!;
          const dy = positions[t + 1]! - positions[s + 1]!;
          const dz = positions[t + 2]! - positions[s + 2]!;
          const reach = Math.sqrt(dx * dx + dy * dy + dz * dz) / this.reference;
          const fade = this.highContrast ? 1 : Math.max(0.3, 1 / (1 + reach * reach * 0.6));
          const strength = visible * runtime.edgeLevel[edge]! * gain * fade;
          const r = edgeColors[edge * 3]! * strength;
          const g = edgeColors[edge * 3 + 1]! * strength;
          const b = edgeColors[edge * 3 + 2]! * strength;
          batch.colors[o] = r * 0.45;
          batch.colors[o + 1] = g * 0.45;
          batch.colors[o + 2] = b * 0.45;
          batch.colors[o + 3] = r;
          batch.colors[o + 4] = g;
          batch.colors[o + 5] = b;
        }
        if (settled || moved) {
          // Each dash pattern starts at the source, so dashes read the same on every edge.
          const dx = batch.positions[o + 3]! - batch.positions[o]!;
          const dy = batch.positions[o + 4]! - batch.positions[o + 1]!;
          const dz = batch.positions[o + 5]! - batch.positions[o + 2]!;
          batch.distances[k * 2] = 0;
          batch.distances[k * 2 + 1] = Math.hypot(dx, dy, dz);
        }
      });
      batch.positionBuffer.needsUpdate = true;
      batch.colorBuffer.needsUpdate = true;
      batch.distanceBuffer.needsUpdate = true;
    }
  }

  get drawCalls(): number {
    return this.batches.length;
  }

  dispose() {
    for (const batch of this.batches) {
      batch.geometry.dispose();
      batch.material.dispose();
    }
    this.batches = [];
    this.object.clear();
  }
}
