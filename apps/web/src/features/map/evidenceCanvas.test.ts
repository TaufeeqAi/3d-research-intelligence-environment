import type { GraphEdgeEvidenceList } from "@research/api-client";
import { describe, expect, it } from "vitest";

import { edge, edgeEvidence, evidenceQuote, id } from "../../test/fixtures";
import {
  ALPHA,
  BETA,
  CITES,
  DELTA,
  GAMMA,
  MENTIONS,
  OMEGA,
  PROPOSES,
  testScene,
} from "../../test/mapScene";
import {
  buildEvidenceCanvas,
  evidenceNodeId,
  evidenceRequest,
  isEvidenceNode,
  quoteLabel,
} from "./evidenceCanvas";
import { toMapGraph } from "./model";

const graph = toMapGraph(testScene(), 1);

describe("evidenceRequest", () => {
  it("asks for statements before structural edges, the best evidenced first", () => {
    // Alpha: PROPOSES (4 spans, two statements), CITES (1), MENTIONS (structural, 9).
    expect(evidenceRequest(graph, ALPHA)).toEqual([id(2102), id(2112), id(2101), id(2104)]);
  });

  it("stops at the cap", () => {
    expect(evidenceRequest(graph, ALPHA, 3)).toEqual([id(2102), id(2112), id(2101)]);
  });

  it("asks for nothing without a focus in the graph", () => {
    expect(evidenceRequest(graph, null)).toEqual([]);
    expect(evidenceRequest(graph, id(9999))).toEqual([]);
    expect(evidenceRequest(graph, OMEGA)).toEqual([]);
  });
});

describe("quoteLabel", () => {
  it("shows the opening words and the page", () => {
    expect(
      quoteLabel(evidenceQuote({ text: "Short  quote\n here", page_start: 3, page_end: 3 })),
    ).toBe("“Short quote here” · p. 3");
    expect(
      quoteLabel(evidenceQuote({ text: "a".repeat(50), page_start: 3, page_end: 4 }), 10),
    ).toBe(`“${"a".repeat(10)}…” · pp. 3–4`);
  });
});

describe("buildEvidenceCanvas", () => {
  const proposes = edgeEvidence({
    edge: edge({ id: id(2102), predicate: "PROPOSES" }),
    quotes: [
      evidenceQuote({ span_id: id(3001), text: "We propose Gamma diffusion." }),
      evidenceQuote({ span_id: id(3002), text: "Gamma removes the noise schedule." }),
    ],
  });
  const proposesAgain = edgeEvidence({
    edge: edge({ id: id(2112), predicate: "PROPOSES" }),
    // The same passage supports a second statement of the same relation.
    quotes: [evidenceQuote({ span_id: id(3001), text: "We propose Gamma diffusion." })],
  });
  const cites = edgeEvidence({
    edge: edge({ id: id(2101), predicate: "CITES" }),
    quotes: [evidenceQuote({ span_id: id(3003), text: "Beta [12] predicts video." })],
  });
  const stranger = edgeEvidence({
    edge: edge({ id: id(2999), predicate: "CITES" }),
    quotes: [evidenceQuote({ span_id: id(3004) })],
  });
  const evidence: GraphEdgeEvidenceList = {
    projection_version: 3,
    items: [proposes, proposesAgain, cites, stranger],
    missing: [],
  };

  it("is empty without a focus in the graph", () => {
    expect(buildEvidenceCanvas(graph, null, evidence).scene).toEqual({ nodes: [], edges: [] });
    expect(buildEvidenceCanvas(graph, id(9999), evidence).scene.nodes).toEqual([]);
  });

  it("shows the focus and its neighbours before the evidence arrives", () => {
    const canvas = buildEvidenceCanvas(graph, ALPHA, undefined);
    expect(canvas.scene.nodes.map((node) => node.id)).toEqual([ALPHA, BETA, GAMMA, DELTA]);
    expect(canvas.scene.edges.map((line) => line.id)).toEqual([CITES, PROPOSES, MENTIONS]);
    expect(canvas.quotes.size).toBe(0);
  });

  it("adds one evidence node per passage, hung off the neighbour the statement reaches", () => {
    const canvas = buildEvidenceCanvas(graph, ALPHA, evidence);
    const spans = canvas.scene.nodes.filter((node) => isEvidenceNode(node.id));
    expect(spans.map((node) => node.id)).toEqual([
      evidenceNodeId(id(3001)),
      evidenceNodeId(id(3002)),
      evidenceNodeId(id(3003)),
    ]);
    expect(spans.every((node) => node.kind === "evidence")).toBe(true);
    expect(spans[0]?.label).toBe("“We propose Gamma diffusion.” · p. 6");

    const link = canvas.scene.edges.find(
      (line) => line.id === `evidence-link:${PROPOSES}:${id(3001)}`,
    );
    expect(link).toMatchObject({
      source: GAMMA,
      target: evidenceNodeId(id(3001)),
      predicate: "EVIDENCE",
      review: "proposed",
    });
    expect(canvas.links.get(`evidence-link:${PROPOSES}:${id(3001)}`)).toBe(PROPOSES);
    expect(canvas.links.get(`evidence-link:${CITES}:${id(3003)}`)).toBe(CITES);
  });

  it("keeps every statement a shared passage supports", () => {
    const canvas = buildEvidenceCanvas(graph, ALPHA, evidence);
    const shared = canvas.quotes.get(evidenceNodeId(id(3001)));
    expect(shared?.statements.map((statement) => statement.edge.id)).toEqual([id(2102), id(2112)]);
    expect(shared?.statements.every((statement) => statement.sceneEdgeId === PROPOSES)).toBe(true);
    // One line per passage and map edge, however many statements share it.
    expect(
      canvas.scene.edges.filter((line) => line.target === evidenceNodeId(id(3001))),
    ).toHaveLength(1);
  });

  it("ignores evidence for edges that do not touch the focus", () => {
    const canvas = buildEvidenceCanvas(graph, ALPHA, evidence);
    expect(canvas.quotes.has(evidenceNodeId(id(3004)))).toBe(false);
  });
});
