import {
  BackSide,
  Color,
  DynamicDrawUsage,
  Group,
  InstancedBufferAttribute,
  InstancedMesh,
  ShaderMaterial,
  type BufferGeometry,
} from "three";

import { SCENE_SURFACE, type SceneShape } from "../styles";
import { createShapeGeometry } from "./geometries";
import type { SceneModel } from "./model";
import type { SceneRuntime } from "./runtime";
import { NODE_FRAGMENT, NODE_VERTEX } from "./shaders";

interface ShapeBatch {
  shape: SceneShape;
  /** Node index of each instance. */
  nodes: Uint32Array;
  geometry: BufferGeometry;
  mesh: InstancedMesh;
  outline: InstancedMesh | null;
  state: InstancedBufferAttribute;
}

function createMaterial(outline: boolean): ShaderMaterial {
  const material = new ShaderMaterial({
    vertexShader: NODE_VERTEX,
    fragmentShader: NODE_FRAGMENT,
    uniforms: {
      uBackground: { value: new Color(SCENE_SURFACE.background) },
      uHighContrast: { value: 0 },
      uOutline: { value: outline ? 0.28 : 0 },
      uOutlinePass: { value: outline ? 1 : 0 },
      uOutlineColor: { value: new Color("#ffffff") },
      uTime: { value: 0 },
      uShimmer: { value: 1 },
    },
  });
  if (outline) material.side = BackSide;
  return material;
}

/**
 * Draws every node with one instanced mesh per shape: a dozen draw calls whatever the size of
 * the graph. Positions live in the instance matrices; visibility, dimming and glow in a small
 * per-instance attribute the shader animates from, so nothing is rebuilt when they change.
 */
export class NodeRenderer {
  readonly object = new Group();
  private batches: ShapeBatch[] = [];
  private material = createMaterial(false);
  private outlineMaterial = createMaterial(true);
  private positionsVersion = -1;
  private stateVersion = -1;
  private highContrast = false;

  constructor(private readonly model: SceneModel) {
    this.object.name = "nodes";
    const byShape = new Map<SceneShape, number[]>();
    for (let i = 0; i < model.nodeCount; i += 1) {
      const shape = model.shapes[i]!;
      let list = byShape.get(shape);
      if (!list) {
        list = [];
        byShape.set(shape, list);
      }
      list.push(i);
    }
    for (const [shape, list] of byShape) {
      const nodes = Uint32Array.from(list);
      const geometry = createShapeGeometry(shape);
      const colors = new Float32Array(nodes.length * 3);
      nodes.forEach((node, k) => colors.set(model.colors.subarray(node * 3, node * 3 + 3), k * 3));
      geometry.setAttribute("aColor", new InstancedBufferAttribute(colors, 3));
      const state = new InstancedBufferAttribute(new Float32Array(nodes.length * 4), 4);
      state.setUsage(DynamicDrawUsage);
      geometry.setAttribute("aState", state);
      const mesh = new InstancedMesh(geometry, this.material, nodes.length);
      mesh.instanceMatrix.setUsage(DynamicDrawUsage);
      // Bounds change with every layout; the scene is small enough to always draw.
      mesh.frustumCulled = false;
      mesh.name = `nodes:${shape}`;
      this.object.add(mesh);
      this.batches.push({ shape, nodes, geometry, mesh, outline: null, state });
    }
  }

  setHighContrast(enabled: boolean) {
    if (enabled === this.highContrast) return;
    this.highContrast = enabled;
    this.material.uniforms.uHighContrast!.value = enabled ? 1 : 0;
    for (const batch of this.batches) {
      if (enabled && !batch.outline) {
        // The outline is the same instances drawn again, a little larger, back faces only.
        const outline = new InstancedMesh(batch.geometry, this.outlineMaterial, batch.nodes.length);
        outline.instanceMatrix = batch.mesh.instanceMatrix;
        outline.frustumCulled = false;
        outline.renderOrder = -1;
        batch.outline = outline;
        this.object.add(outline);
      }
      if (batch.outline) batch.outline.visible = enabled;
    }
  }

  /** Stills the shimmer of the shells under reduced motion. */
  setReducedMotion(reduced: boolean) {
    this.material.uniforms.uShimmer!.value = reduced ? 0 : 1;
  }

  tick(time: number) {
    this.material.uniforms.uTime!.value = time;
  }

  /** Uploads what changed since the last frame. */
  sync(runtime: SceneRuntime) {
    if (runtime.positionsVersion !== this.positionsVersion) {
      this.positionsVersion = runtime.positionsVersion;
      const { positions } = runtime;
      for (const batch of this.batches) {
        const matrices = batch.mesh.instanceMatrix.array as Float32Array;
        batch.nodes.forEach((node, k) => {
          const r = this.model.radii[node]!;
          const o = k * 16;
          matrices[o] = r;
          matrices[o + 1] = 0;
          matrices[o + 2] = 0;
          matrices[o + 3] = 0;
          matrices[o + 4] = 0;
          matrices[o + 5] = r;
          matrices[o + 6] = 0;
          matrices[o + 7] = 0;
          matrices[o + 8] = 0;
          matrices[o + 9] = 0;
          matrices[o + 10] = r;
          matrices[o + 11] = 0;
          matrices[o + 12] = positions[node * 3]!;
          matrices[o + 13] = positions[node * 3 + 1]!;
          matrices[o + 14] = positions[node * 3 + 2]!;
          matrices[o + 15] = 1;
        });
        batch.mesh.instanceMatrix.needsUpdate = true;
      }
    }
    if (runtime.nodeStateVersion !== this.stateVersion) {
      this.stateVersion = runtime.nodeStateVersion;
      for (const batch of this.batches) {
        const state = batch.state.array as Float32Array;
        batch.nodes.forEach((node, k) => {
          state[k * 4] = runtime.nodeVisible[node]!;
          state[k * 4 + 1] = runtime.nodeLevel[node]!;
          state[k * 4 + 2] = runtime.nodeGlow[node]!;
          state[k * 4 + 3] = this.model.flagged[node]!;
        });
        batch.state.needsUpdate = true;
      }
    }
  }

  get drawCalls(): number {
    return this.batches.length * (this.highContrast ? 2 : 1);
  }

  dispose() {
    for (const batch of this.batches) {
      batch.geometry.dispose();
      batch.mesh.dispose();
      batch.outline?.dispose();
    }
    this.batches = [];
    this.material.dispose();
    this.outlineMaterial.dispose();
    this.object.clear();
  }
}
