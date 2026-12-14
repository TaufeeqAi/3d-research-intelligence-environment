import { describe, expect, it } from "vitest";

import { toLayoutGraph } from "./graph";
import { LayoutCancelled, LayoutRunner } from "./runner";

const graph = toLayoutGraph({
  nodes: [
    { id: "a", label: "A", kind: "paper" },
    { id: "b", label: "B", kind: "method" },
  ],
  edges: [{ id: "1", source: "a", target: "b", predicate: "PROPOSES" }],
});

describe("LayoutRunner", () => {
  it("runs on the main thread when no worker can be made", async () => {
    const runner = new LayoutRunner(null);
    const outcome = await runner.run({ mode: "relations", graph, options: { focusId: "a" } });

    expect(outcome.thread).toBe("main");
    expect(outcome.result.positions).toHaveLength(6);
    runner.dispose();
  });

  it("cancels a job that a newer one replaces", async () => {
    const runner = new LayoutRunner(null);
    const first = runner.run({ mode: "galaxy", graph, options: {} });
    const second = runner.run({ mode: "timeline", graph, options: {} });

    await expect(first).rejects.toBeInstanceOf(LayoutCancelled);
    await expect(second).resolves.toMatchObject({ thread: "main" });
    runner.dispose();
  });

  it("refuses work after disposal", async () => {
    const runner = new LayoutRunner(null);
    runner.dispose();

    await expect(runner.run({ mode: "galaxy", graph, options: {} })).rejects.toBeInstanceOf(
      LayoutCancelled,
    );
  });
});
