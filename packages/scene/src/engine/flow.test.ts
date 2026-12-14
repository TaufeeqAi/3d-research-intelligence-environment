import { describe, expect, it } from "vitest";

import { planPulses, pulseBrightness, pulseSpeed } from "./flow";

const statements = Uint8Array.from([1, 0, 1, 1, 0]);
const weights = Float32Array.from([1, 1, 4, 9, 2]);

describe("planPulses", () => {
  it("gives every statement a pulse, heavier ones more, then structural edges a faint one", () => {
    const plan = planPulses(statements, weights, 100);
    expect([...plan.edges]).toEqual([0, 2, 3, 2, 3, 3, 1, 4]);
    expect([...plan.lane]).toEqual([0, 0, 0, 1, 1, 2, 0, 0]);
    expect([...plan.structural]).toEqual([0, 0, 0, 0, 0, 0, 1, 1]);
  });

  it("spends a small budget on statements before anything else", () => {
    expect([...planPulses(statements, weights, 2).edges]).toEqual([0, 2]);
    expect([...planPulses(statements, weights, 4).edges]).toEqual([0, 2, 3, 2]);
    expect(planPulses(statements, weights, 0).edges.length).toBe(0);
  });

  it("handles a graph with nothing but structural edges", () => {
    const plan = planPulses(Uint8Array.from([0, 0]), Float32Array.from([1, 1]), 10);
    expect([...plan.edges]).toEqual([0, 1]);
    expect([...plan.structural]).toEqual([1, 1]);
  });
});

describe("pulseSpeed", () => {
  it("is faster on heavier statements, and slow on structural edges", () => {
    expect(pulseSpeed(8, 0.5, false)).toBeGreaterThan(pulseSpeed(1, 0.5, false));
    expect(pulseSpeed(1, 0.5, true)).toBeLessThan(pulseSpeed(1, 0.5, false));
  });

  it("stays within a band, however heavy the edge", () => {
    expect(pulseSpeed(1e6, 1, false)).toBeLessThanOrEqual(2 * 4.2);
    expect(pulseSpeed(0, 0, false)).toBeGreaterThan(0);
  });
});

describe("pulseBrightness", () => {
  it("keeps a sparse map at full brightness and dims a dense one", () => {
    expect(pulseBrightness(0)).toBe(1);
    expect(pulseBrightness(300)).toBe(1);
    expect(pulseBrightness(6000)).toBeCloseTo(0.5);
    expect(pulseBrightness(9000)).toBeLessThan(pulseBrightness(6000));
  });
});
