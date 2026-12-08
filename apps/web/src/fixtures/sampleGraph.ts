import type { SceneGraph } from "@research/scene";

/**
 * Placeholder graph for exercising the scene before real graph data exists (milestone M5).
 * Labels are deliberately generic: this is not extracted from any paper.
 */
export const sampleGraph: SceneGraph = {
  nodes: [
    { id: "sample-paper-a", label: "Paper A", kind: "paper" },
    { id: "sample-paper-b", label: "Paper B", kind: "paper" },
    { id: "sample-paper-c", label: "Paper C", kind: "paper" },
    { id: "sample-method-m", label: "Method M", kind: "method" },
    { id: "sample-method-n", label: "Method N", kind: "method" },
    { id: "sample-dataset-d", label: "Dataset D", kind: "dataset" },
    { id: "sample-metric-x", label: "Metric X", kind: "metric" },
  ],
  edges: [
    { id: "e1", source: "sample-paper-a", target: "sample-method-m", predicate: "PROPOSES" },
    { id: "e2", source: "sample-paper-b", target: "sample-method-n", predicate: "PROPOSES" },
    { id: "e3", source: "sample-method-n", target: "sample-method-m", predicate: "EXTENDS" },
    { id: "e4", source: "sample-paper-b", target: "sample-paper-a", predicate: "CITES" },
    { id: "e5", source: "sample-paper-c", target: "sample-paper-b", predicate: "CITES" },
    { id: "e6", source: "sample-paper-a", target: "sample-dataset-d", predicate: "USES_DATASET" },
    { id: "e7", source: "sample-paper-b", target: "sample-dataset-d", predicate: "USES_DATASET" },
    { id: "e8", source: "sample-paper-b", target: "sample-metric-x", predicate: "MEASURED_WITH" },
  ],
};
