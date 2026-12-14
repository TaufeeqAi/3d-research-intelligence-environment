import type { EmphasisTargets } from "./emphasis";
import type { SceneModel } from "./model";

/** Seconds a layout change takes to play out. */
const TWEEN_SECONDS = 1.4;
/** Exponential rate of fades and dimming, per second. */
const FADE_RATE = 9;
const SNAP = 0.003;

function easeInOutCubic(t: number): number {
  return t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
}

/**
 * The animated state of the scene: where each node is now, and how visible, dimmed and lit
 * each node and edge is now. Targets come from layouts and emphasis; `step` moves the current
 * values towards them. Version counters tell renderers when to upload, so an idle scene
 * uploads nothing.
 */
export class SceneRuntime {
  nodeCount = 0;
  edgeCount = 0;
  /** Displayed positions, x y z per node. */
  positions = new Float32Array(0);
  private from = new Float32Array(0);
  private to = new Float32Array(0);
  private tween = 1;

  nodeVisible = new Float32Array(0);
  nodeLevel = new Float32Array(0);
  nodeGlow = new Float32Array(0);
  edgeVisible = new Float32Array(0);
  edgeLevel = new Float32Array(0);
  private targets: EmphasisTargets | null = null;

  positionsVersion = 0;
  nodeStateVersion = 0;
  edgeStateVersion = 0;
  /** The tween just finished: renderers refresh what they skip while moving (dash lengths). */
  settledVersion = 0;

  /**
   * Starts drawing a new graph. Nodes that were already on screen keep their place, so a
   * refreshed graph does not jump; new nodes start at `seed`.
   */
  reset(model: SceneModel, seed: Float32Array, previous?: SceneModel | null) {
    const positions = seed.slice();
    if (previous && previous.nodeCount > 0) {
      for (let i = 0; i < model.nodeCount; i += 1) {
        const before = previous.index.get(model.ids[i]!);
        if (before === undefined || before * 3 + 2 >= this.positions.length) continue;
        positions[i * 3] = this.positions[before * 3]!;
        positions[i * 3 + 1] = this.positions[before * 3 + 1]!;
        positions[i * 3 + 2] = this.positions[before * 3 + 2]!;
      }
    }
    this.nodeCount = model.nodeCount;
    this.edgeCount = model.edgeCount;
    this.positions = positions;
    this.from = positions.slice();
    this.to = positions.slice();
    this.tween = 1;
    // Everything fades in from nothing.
    this.nodeVisible = new Float32Array(model.nodeCount);
    this.nodeLevel = new Float32Array(model.nodeCount).fill(1);
    this.nodeGlow = new Float32Array(model.nodeCount);
    this.edgeVisible = new Float32Array(model.edgeCount);
    this.edgeLevel = new Float32Array(model.edgeCount).fill(1);
    this.targets = null;
    this.bumpAll();
  }

  /** Moves nodes to a new layout, animated or at once. */
  setLayout(target: Float32Array, animate: boolean) {
    if (target.length !== this.positions.length) return;
    if (!animate) {
      this.positions.set(target);
      this.from = target.slice();
      this.to = target.slice();
      this.tween = 1;
      this.positionsVersion += 1;
      this.settledVersion += 1;
      return;
    }
    this.from = this.positions.slice();
    this.to = target.slice();
    this.tween = 0;
  }

  setEmphasis(targets: EmphasisTargets, animate: boolean) {
    if (targets.nodeVisible.length !== this.nodeCount) return;
    if (targets.edgeVisible.length !== this.edgeCount) return;
    this.targets = targets;
    if (!animate) {
      this.nodeVisible.set(targets.nodeVisible);
      this.nodeLevel.set(targets.nodeLevel);
      this.nodeGlow.set(targets.nodeGlow);
      this.edgeVisible.set(targets.edgeVisible);
      this.edgeLevel.set(targets.edgeLevel);
      this.nodeStateVersion += 1;
      this.edgeStateVersion += 1;
    }
  }

  /** Advances animations by `delta` seconds. */
  step(delta: number) {
    const dt = Math.min(Math.max(delta, 0), 0.1);
    if (this.tween < 1) {
      this.tween = Math.min(1, this.tween + dt / TWEEN_SECONDS);
      const t = easeInOutCubic(this.tween);
      const { from, to, positions } = this;
      for (let i = 0; i < positions.length; i += 1) {
        positions[i] = from[i]! + (to[i]! - from[i]!) * t;
      }
      this.positionsVersion += 1;
      if (this.tween === 1) this.settledVersion += 1;
    }
    const targets = this.targets;
    if (!targets) return;
    const k = 1 - Math.exp(-FADE_RATE * dt);
    if (
      approach(this.nodeVisible, targets.nodeVisible, k) |
      approach(this.nodeLevel, targets.nodeLevel, k) |
      approach(this.nodeGlow, targets.nodeGlow, k)
    ) {
      this.nodeStateVersion += 1;
    }
    if (
      approach(this.edgeVisible, targets.edgeVisible, k) |
      approach(this.edgeLevel, targets.edgeLevel, k)
    ) {
      this.edgeStateVersion += 1;
    }
  }

  get moving(): boolean {
    return this.tween < 1;
  }

  private bumpAll() {
    this.positionsVersion += 1;
    this.nodeStateVersion += 1;
    this.edgeStateVersion += 1;
    this.settledVersion += 1;
  }
}

/** Moves `current` towards `target` by fraction `k`; returns 1 if anything changed. */
function approach(current: Float32Array, target: Float32Array, k: number): number {
  let changed = 0;
  for (let i = 0; i < current.length; i += 1) {
    const value = current[i]!;
    const goal = target[i]!;
    if (value === goal) continue;
    const next = value + (goal - value) * k;
    current[i] = Math.abs(goal - next) < SNAP ? goal : next;
    changed = 1;
  }
  return changed;
}
