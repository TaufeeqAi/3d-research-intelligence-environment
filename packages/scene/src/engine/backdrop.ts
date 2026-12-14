import {
  AdditiveBlending,
  BackSide,
  BufferAttribute,
  BufferGeometry,
  Color,
  Group,
  Mesh,
  Points,
  ShaderMaterial,
  SphereGeometry,
  type Camera,
} from "three";

import { fibonacciDirection } from "../layout/common";
import { createRandom } from "../random";
import { SCENE_SURFACE } from "../styles";
import { NEBULA_FRAGMENT, NEBULA_VERTEX, STAR_FRAGMENT, STAR_VERTEX } from "./shaders";

interface StarLayer {
  points: Points;
  geometry: BufferGeometry;
  /** How much the layer follows the camera: 1 is at infinity, less moves with parallax. */
  follow: number;
}

const STAR_TINTS = ["#ffffff", "#cfe0ff", "#a9c4ff", "#ffe9c7", "#ffd2b0"];

/**
 * The sky: a slow nebula on a sphere around the camera and three layers of stars. The layers
 * follow the camera by different amounts, so moving through the map gives a faint parallax,
 * the cue that this is a space and not a picture. Drawn first and never written to depth.
 */
export class Backdrop {
  readonly object = new Group();
  private readonly nebulaGeometry = new SphereGeometry(1, 48, 32);
  private readonly nebulaMaterial: ShaderMaterial;
  private readonly starMaterial: ShaderMaterial;
  private readonly nebula: Mesh;
  private layers: StarLayer[] = [];
  private starCount = -1;

  constructor() {
    this.object.name = "backdrop";
    this.nebulaMaterial = new ShaderMaterial({
      vertexShader: NEBULA_VERTEX,
      fragmentShader: NEBULA_FRAGMENT,
      uniforms: {
        uTime: { value: 0 },
        uIntensity: { value: 1 },
        uBase: { value: new Color(SCENE_SURFACE.background) },
      },
      side: BackSide,
      depthWrite: false,
      depthTest: false,
    });
    this.nebula = new Mesh(this.nebulaGeometry, this.nebulaMaterial);
    this.nebula.scale.setScalar(5000);
    this.nebula.renderOrder = -20;
    this.nebula.frustumCulled = false;
    this.object.add(this.nebula);

    this.starMaterial = new ShaderMaterial({
      vertexShader: STAR_VERTEX,
      fragmentShader: STAR_FRAGMENT,
      uniforms: { uTime: { value: 0 }, uPixelRatio: { value: 1 } },
      transparent: true,
      depthWrite: false,
      depthTest: false,
      blending: AdditiveBlending,
    });
  }

  /** Rebuilds the stars for a new budget (quality level). */
  setStarCount(count: number) {
    if (count === this.starCount) return;
    this.starCount = count;
    for (const layer of this.layers) {
      this.object.remove(layer.points);
      layer.geometry.dispose();
    }
    const random = createRandom(42);
    const tint = new Color();
    const specs = [
      { share: 0.55, radius: 3800, follow: 1, size: [0.8, 1.8] },
      { share: 0.3, radius: 2400, follow: 0.9, size: [1, 2.2] },
      { share: 0.15, radius: 1500, follow: 0.75, size: [1.2, 2.8] },
    ] as const;
    this.layers = specs.map((spec) => {
      const n = Math.max(1, Math.round(count * spec.share));
      const positions = new Float32Array(n * 3);
      const sizes = new Float32Array(n);
      const seeds = new Float32Array(n);
      const colors = new Float32Array(n * 3);
      for (let i = 0; i < n; i += 1) {
        // A jittered Fibonacci lattice: even coverage without visible rows.
        const [x, y, z] = fibonacciDirection(Math.floor(random() * n * 4), n * 4);
        positions.set([x * spec.radius, y * spec.radius, z * spec.radius], i * 3);
        const roll = random();
        sizes[i] = spec.size[0] + Math.pow(roll, 6) * (spec.size[1] - spec.size[0]) * 2;
        seeds[i] = random();
        tint.set(STAR_TINTS[Math.floor(random() * STAR_TINTS.length)]!);
        const brightness = 0.25 + Math.pow(random(), 3) * 0.9;
        colors.set([tint.r * brightness, tint.g * brightness, tint.b * brightness], i * 3);
      }
      const geometry = new BufferGeometry();
      geometry.setAttribute("position", new BufferAttribute(positions, 3));
      geometry.setAttribute("aSize", new BufferAttribute(sizes, 1));
      geometry.setAttribute("aSeed", new BufferAttribute(seeds, 1));
      geometry.setAttribute("aColor", new BufferAttribute(colors, 3));
      const points = new Points(geometry, this.starMaterial);
      points.frustumCulled = false;
      points.renderOrder = -19;
      this.object.add(points);
      return { points, geometry, follow: spec.follow };
    });
  }

  setIntensity(intensity: number) {
    this.nebulaMaterial.uniforms.uIntensity!.value = intensity;
  }

  tick(time: number, camera: Camera, pixelRatio: number) {
    this.nebulaMaterial.uniforms.uTime!.value = time;
    this.starMaterial.uniforms.uTime!.value = time;
    this.starMaterial.uniforms.uPixelRatio!.value = pixelRatio;
    this.nebula.position.copy(camera.position);
    for (const layer of this.layers) {
      layer.points.position.copy(camera.position).multiplyScalar(layer.follow);
    }
  }

  get drawCalls(): number {
    return 1 + this.layers.length;
  }

  dispose() {
    for (const layer of this.layers) layer.geometry.dispose();
    this.layers = [];
    this.starCount = -1;
    this.nebulaGeometry.dispose();
    this.nebulaMaterial.dispose();
    this.starMaterial.dispose();
    this.object.clear();
  }
}
