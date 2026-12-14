import type { WebGLRenderer } from "three";

export interface FrameReport {
  fps: number;
  drawCalls: number;
}

/**
 * Measures the renderer: frames per second over about a second, and draw calls per frame.
 * The post-processing chain renders several passes per frame, so the renderer's own counters
 * are made to accumulate over the whole frame and are read and reset at the start of the next.
 */
export class RendererProbe {
  private frames = 0;
  private elapsed = 0;
  private drawCalls = 0;
  private previousAutoReset = true;

  attach(renderer: WebGLRenderer) {
    this.previousAutoReset = renderer.info.autoReset;
    renderer.info.autoReset = false;
    renderer.info.reset();
  }

  detach(renderer: WebGLRenderer) {
    renderer.info.autoReset = this.previousAutoReset;
  }

  /** Call at the start of every frame; returns a report about once a second. */
  frame(renderer: WebGLRenderer, delta: number): FrameReport | null {
    this.drawCalls = renderer.info.render.calls;
    renderer.info.reset();
    this.frames += 1;
    this.elapsed += delta;
    if (this.elapsed < 1) return null;
    const report = { fps: Math.round(this.frames / this.elapsed), drawCalls: this.drawCalls };
    this.frames = 0;
    this.elapsed = 0;
    return report;
  }
}
