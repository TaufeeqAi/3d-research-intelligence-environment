import {
  AdditiveBlending,
  BufferAttribute,
  BufferGeometry,
  CircleGeometry,
  Color,
  Group,
  LineBasicMaterial,
  LineSegments,
  Mesh,
  ShaderMaterial,
} from "three";

import type { LayoutGuide } from "../layout/common";
import { SCENE_SURFACE } from "../styles";
import type { Vec3 } from "../types";
import { SWEEP_FRAGMENT, SWEEP_VERTEX } from "./shaders";

const RING_SEGMENTS = 160;

function ringPoint(center: Vec3, radius: number, axis: "x" | "y" | "z", angle: number): Vec3 {
  const a = Math.cos(angle) * radius;
  const b = Math.sin(angle) * radius;
  if (axis === "y") return [center[0] + a, center[1], center[2] + b];
  if (axis === "x") return [center[0], center[1] + a, center[2] + b];
  return [center[0] + a, center[1] + b, center[2]];
}

/**
 * The quiet geometry that explains a layout: hop shells, year rings, the time axis and a
 * radar-like floor with a slow sweep. Two draw calls at most, in guide colours far below the
 * data's, never written to depth, so they can never hide a node.
 */
export class GuideRenderer {
  readonly object = new Group();
  private readonly lines: LineSegments;
  private geometry = new BufferGeometry();
  private readonly sweep: Mesh<CircleGeometry, ShaderMaterial>;
  private readonly material = new LineBasicMaterial({
    vertexColors: true,
    transparent: true,
    depthWrite: false,
    blending: AdditiveBlending,
  });

  constructor() {
    this.lines = new LineSegments(this.geometry, this.material);
    this.lines.frustumCulled = false;
    this.lines.renderOrder = -5;
    this.sweep = new Mesh(
      new CircleGeometry(1, 96),
      new ShaderMaterial({
        vertexShader: SWEEP_VERTEX,
        fragmentShader: SWEEP_FRAGMENT,
        uniforms: {
          uTime: { value: 0 },
          uColor: { value: new Color(SCENE_SURFACE.guideStrong) },
          uOpacity: { value: 0.55 },
        },
        transparent: true,
        depthWrite: false,
        blending: AdditiveBlending,
      }),
    );
    // Circle geometry lies in the xy plane; the floor is the xz plane.
    this.sweep.rotation.x = -Math.PI / 2;
    this.sweep.frustumCulled = false;
    this.sweep.renderOrder = -6;
    this.sweep.visible = false;
    this.object.add(this.sweep, this.lines);
    this.object.name = "guides";
  }

  tick(time: number) {
    this.sweep.material.uniforms.uTime!.value = time;
  }

  setGuides(guides: readonly LayoutGuide[], highContrast: boolean) {
    const positions: number[] = [];
    const colors: number[] = [];
    const normal = new Color(SCENE_SURFACE.guide).multiplyScalar(highContrast ? 2.2 : 1);
    const strong = new Color(SCENE_SURFACE.guideStrong).multiplyScalar(highContrast ? 2 : 1);
    const scratch = new Color();
    this.sweep.visible = false;
    const push = (a: Vec3, b: Vec3, colourA: Color, colourB: Color = colourA) => {
      positions.push(a[0], a[1], a[2], b[0], b[1], b[2]);
      colors.push(colourA.r, colourA.g, colourA.b, colourB.r, colourB.g, colourB.b);
    };

    for (const guide of guides) {
      if (guide.type === "ring") {
        const colour = guide.strong ? strong : normal;
        for (let s = 0; s < RING_SEGMENTS; s += 1) {
          const a0 = (2 * Math.PI * s) / RING_SEGMENTS;
          const a1 = (2 * Math.PI * (s + 1)) / RING_SEGMENTS;
          push(
            ringPoint(guide.center, guide.radius, guide.axis, a0),
            ringPoint(guide.center, guide.radius, guide.axis, a1),
            colour,
          );
        }
      } else if (guide.type === "axis") {
        push(guide.from, guide.to, guide.strong ? strong : normal);
      } else {
        // A polar floor: rings and spokes fading towards the edge, like a radar screen. The
        // sweep would compete with the data under high contrast, so it stays off there.
        const rings = 7;
        const outer = guide.size / 2;
        this.sweep.visible = !highContrast;
        this.sweep.position.set(0, guide.y - 0.01, 0);
        this.sweep.scale.setScalar(outer);
        for (let r = 1; r <= rings; r += 1) {
          const radius = (outer * r) / rings;
          const fade = 1 - (r - 1) / rings;
          scratch.copy(r % 3 === 0 ? strong : normal).multiplyScalar(0.35 + 0.65 * fade);
          for (let s = 0; s < RING_SEGMENTS; s += 1) {
            const a0 = (2 * Math.PI * s) / RING_SEGMENTS;
            const a1 = (2 * Math.PI * (s + 1)) / RING_SEGMENTS;
            push(
              ringPoint([0, guide.y, 0], radius, "y", a0),
              ringPoint([0, guide.y, 0], radius, "y", a1),
              scratch.clone(),
            );
          }
        }
        const spokes = 24;
        const dark = new Color(0, 0, 0);
        for (let s = 0; s < spokes; s += 1) {
          const angle = (2 * Math.PI * s) / spokes;
          push(
            ringPoint([0, guide.y, 0], outer / rings, "y", angle),
            ringPoint([0, guide.y, 0], outer, "y", angle),
            s % 6 === 0 ? strong : normal,
            dark,
          );
        }
      }
    }

    // A fresh geometry per change: guides change only with the layout, and replacing the
    // attributes of a live geometry would leave the old GPU buffers behind.
    const geometry = new BufferGeometry();
    geometry.setAttribute("position", new BufferAttribute(Float32Array.from(positions), 3));
    geometry.setAttribute("color", new BufferAttribute(Float32Array.from(colors), 3));
    this.geometry.dispose();
    this.geometry = geometry;
    this.lines.geometry = geometry;
  }

  dispose() {
    this.geometry.dispose();
    this.material.dispose();
    this.sweep.geometry.dispose();
    this.sweep.material.dispose();
  }
}
