import {
  AdditiveBlending,
  Color,
  DynamicDrawUsage,
  Group,
  InstancedMesh,
  Matrix4,
  Mesh,
  PlaneGeometry,
  ShaderMaterial,
} from "three";

import { SCENE_STATUS } from "../styles";
import type { SceneModel } from "./model";
import type { SceneRuntime } from "./runtime";
import { RING_FRAGMENT, RING_VERTEX } from "./shaders";

function ringMaterial(color: string, opacity: number, pulse: boolean, reticle: boolean) {
  return new ShaderMaterial({
    vertexShader: RING_VERTEX,
    fragmentShader: RING_FRAGMENT,
    uniforms: {
      uColor: { value: new Color(color) },
      uOpacity: { value: opacity },
      uTime: { value: 0 },
      uPulse: { value: pulse ? 1 : 0 },
      uReticle: { value: reticle ? 1 : 0 },
    },
    transparent: true,
    depthWrite: false,
    depthTest: false,
    blending: AdditiveBlending,
  });
}

const SELECTION_COLOR = "#f2f6ff";
const HOVER_COLOR = "#9fb3d6";

/**
 * Rings that face the camera: a pulsing reticle on the selected node, a quiet ring on the
 * hovered one, and a red ring on every flagged (retracted) node. Rings are drawn over
 * everything, so a selection is never hidden behind other nodes.
 */
export class MarkerRenderer {
  readonly object = new Group();
  private readonly quad = new PlaneGeometry(2, 2);
  private readonly selectionMaterial = ringMaterial(SELECTION_COLOR, 1.1, true, true);
  private readonly hoverMaterial = ringMaterial(HOVER_COLOR, 0.7, false, false);
  private readonly flagMaterial = ringMaterial(SCENE_STATUS.flagged, 1.4, false, false);
  private readonly selection = new Mesh(this.quad, this.selectionMaterial);
  private readonly hover = new Mesh(this.quad, this.hoverMaterial);
  private readonly flags: InstancedMesh;
  private readonly flagged: Uint32Array;
  private selected = -1;
  private hovered = -1;
  private positionsVersion = -1;
  private stateVersion = -1;
  private readonly matrix = new Matrix4();

  constructor(private readonly model: SceneModel) {
    this.object.name = "markers";
    const flagged: number[] = [];
    for (let i = 0; i < model.nodeCount; i += 1) if (model.flagged[i]) flagged.push(i);
    this.flagged = Uint32Array.from(flagged);
    this.flags = new InstancedMesh(this.quad, this.flagMaterial, Math.max(1, flagged.length));
    this.flags.instanceMatrix.setUsage(DynamicDrawUsage);
    this.flags.count = flagged.length;
    this.flags.frustumCulled = false;
    for (const mesh of [this.selection, this.hover, this.flags]) {
      mesh.renderOrder = 20;
      mesh.frustumCulled = false;
      this.object.add(mesh);
    }
    this.selection.visible = false;
    this.hover.visible = false;
  }

  setTargets(selected: number, hovered: number) {
    this.selected = selected;
    this.hovered = hovered === selected ? -1 : hovered;
    this.positionsVersion = -1;
  }

  tick(time: number) {
    this.selectionMaterial.uniforms.uTime!.value = time;
  }

  sync(runtime: SceneRuntime) {
    const moved = runtime.positionsVersion !== this.positionsVersion;
    const restyled = runtime.nodeStateVersion !== this.stateVersion;
    if (!moved && !restyled) return;
    this.positionsVersion = runtime.positionsVersion;
    this.stateVersion = runtime.nodeStateVersion;
    this.place(this.selection, this.selected, runtime, 2.6);
    this.place(this.hover, this.hovered, runtime, 2.1);
    this.flagged.forEach((node, k) => {
      const visible = runtime.nodeVisible[node]!;
      const scale = this.model.radii[node]! * 1.9 * (visible < 0.05 ? 0 : visible);
      this.matrix.makeScale(scale, scale, scale);
      this.matrix.setPosition(
        runtime.positions[node * 3]!,
        runtime.positions[node * 3 + 1]!,
        runtime.positions[node * 3 + 2]!,
      );
      this.flags.setMatrixAt(k, this.matrix);
    });
    this.flags.instanceMatrix.needsUpdate = true;
  }

  private place(mesh: Mesh, node: number, runtime: SceneRuntime, factor: number) {
    if (node < 0 || node >= runtime.nodeCount || runtime.nodeVisible[node]! < 0.05) {
      mesh.visible = false;
      return;
    }
    mesh.visible = true;
    mesh.position.set(
      runtime.positions[node * 3]!,
      runtime.positions[node * 3 + 1]!,
      runtime.positions[node * 3 + 2]!,
    );
    mesh.scale.setScalar(Math.max(0.9, this.model.radii[node]! * factor));
  }

  get drawCalls(): number {
    return (
      (this.selection.visible ? 1 : 0) +
      (this.hover.visible ? 1 : 0) +
      (this.flags.count > 0 ? 1 : 0)
    );
  }

  dispose() {
    this.quad.dispose();
    this.selectionMaterial.dispose();
    this.hoverMaterial.dispose();
    this.flagMaterial.dispose();
    this.flags.dispose();
    this.object.clear();
  }
}
