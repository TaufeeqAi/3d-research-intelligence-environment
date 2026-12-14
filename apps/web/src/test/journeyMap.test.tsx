import type { GraphEdgeEvidenceList } from "@research/api-client";
import type { ResearchSceneProps, SceneHandle } from "@research/scene";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import type { Ref } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { resetWebGLCheck } from "../features/map/hooks";
import { paths } from "../routes";
import { fakeApi } from "./fakeApi";
import {
  edge,
  edgeEvidence,
  evidenceQuote,
  graphScene,
  id,
  me,
  semanticLayout,
  W,
  workspace,
} from "./fixtures";
import { ALPHA, BETA, CITES, GAMMA, PROPOSES, testScene } from "./mapScene";
import { currentLocation, renderApp } from "./render";

// The research map: the knowledge graph as a space to move through. Every link on it opens to
// the statements and passages it stands for, the semantic view says what its positions mean,
// the table lists the same records for anyone who cannot or would rather not use the canvas,
// and a cut-short map says so and grows around the node a person is looking at.

// The 3D engine needs WebGL, which jsdom lacks. A stand-in draws each node and link as a button
// and records how often it mounted and which graphs it was given.
const engine = vi.hoisted(() => ({
  mounts: 0,
  graphs: new Set<unknown>(),
  flyTo: vi.fn(),
}));

vi.mock("@research/scene", async () => {
  const { createElement, useEffect, useImperativeHandle } = await import("react");
  function ResearchScene(props: ResearchSceneProps & { ref?: Ref<SceneHandle> }) {
    engine.graphs.add(props.graph);
    useEffect(() => {
      engine.mounts += 1;
    }, []);
    useImperativeHandle(props.ref, () => ({
      flyTo: engine.flyTo,
      resetView: () => {},
      zoom: () => {},
    }));
    const { onLayoutState } = props;
    useEffect(() => onLayoutState?.("ready"), [props.graph, props.layout, onLayoutState]);
    return createElement(
      "div",
      { "data-testid": "research-scene", "data-layout": props.layout },
      // Like the engine, a click on empty space clears the node and the edge in one event.
      createElement("button", {
        key: "background",
        type: "button",
        "aria-label": "Scene background",
        onClick: () => {
          props.onSelectNode?.(null);
          props.onSelectEdge?.(null);
        },
      }),
      ...props.graph.nodes.map((node) =>
        createElement("button", {
          key: node.id,
          type: "button",
          "aria-label": `Scene node: ${node.label}`,
          onClick: () => props.onSelectNode?.(node.id),
        }),
      ),
      ...props.graph.edges.map((line) =>
        createElement("button", {
          key: line.id,
          type: "button",
          "aria-label": `Scene link: ${line.id}`,
          onClick: () => props.onSelectEdge?.(line.id),
        }),
      ),
    );
  }
  return { ResearchScene };
});

const SCENE = "GET /api/v1/workspaces/:w/graph/scene";
const SEMANTIC = "GET /api/v1/workspaces/:w/graph/scene/semantic";
const EVIDENCE = "GET /api/v1/workspaces/:w/graph/edges/evidence";

const base = {
  "GET /api/v1/me": { body: me() },
  "GET /api/v1/workspaces/:w": { body: workspace() },
  "GET /api/v1/workspaces/:w/projects": { body: { items: [] } },
};

const VERSION = id(20);
const SPAN = id(3003);

const citesEvidence: GraphEdgeEvidenceList = {
  projection_version: 3,
  items: [
    edgeEvidence({
      edge: edge({
        id: id(2101),
        predicate: "CITES",
        source_node_id: ALPHA,
        target_node_id: BETA,
        review_status: "machine_verified",
        evidence_span_ids: [SPAN],
      }),
      quotes: [
        evidenceQuote({
          span_id: SPAN,
          paper_version_id: VERSION,
          page_start: 4,
          page_end: 4,
          text: "Beta [12] predicts video frames from a single image.",
        }),
      ],
    }),
  ],
  missing: [],
};

const ENGINE_LOAD = { timeout: 5000 };

let matchMedia: typeof window.matchMedia | undefined;

function allowWebGL(allowed: boolean) {
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(((kind: string) =>
    allowed && kind === "webgl2"
      ? ({} as RenderingContext)
      : null) as unknown as typeof HTMLCanvasElement.prototype.getContext);
}

beforeEach(() => {
  engine.mounts = 0;
  engine.graphs.clear();
  engine.flyTo.mockReset();
  resetWebGLCheck();
  allowWebGL(true);
  localStorage.clear();
  // A wide screen: the filters, the map and the inspector side by side.
  matchMedia = window.matchMedia;
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    writable: true,
    value: (query: string) => ({
      matches: query === "(min-width: 1024px)",
      media: query,
      onchange: null,
      addEventListener: () => {},
      removeEventListener: () => {},
      addListener: () => {},
      removeListener: () => {},
      dispatchEvent: () => false,
    }),
  });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    writable: true,
    value: matchMedia,
  });
});

describe("the research map", () => {
  it("opens a link to its statements and quotes, and a quote in the PDF at that span", async () => {
    const api = fakeApi({
      ...base,
      [SCENE]: { body: testScene() },
      [EVIDENCE]: { body: citesEvidence },
    });
    renderApp(`/w/${W}/map?node=${ALPHA}`, api);

    fireEvent.click(
      await screen.findByRole("button", { name: `Scene link: ${CITES}` }, ENGINE_LOAD),
    );
    await waitFor(() => expect(currentLocation()).toContain(`edge=${CITES}`));
    // The selection is announced, not only drawn.
    expect(
      screen.getByText(
        "Selected link: Alpha world model cites Beta video prediction; 1 statement, 1 evidence span.",
      ),
    ).toBeTruthy();

    const inspector = screen.getByRole("region", { name: "Link details" });
    expect(within(inspector).getByText("Citation")).toBeTruthy();
    expect(
      await within(inspector).findByText("Beta [12] predicts video frames from a single image."),
    ).toBeTruthy();
    // The statements are asked for by the graph edges the map edge stands for.
    const [request] = api.callsTo(EVIDENCE);
    expect(request?.url.searchParams.getAll("edge_id")).toEqual([id(2101)]);

    const open = within(inspector).getByRole("link", { name: "Open in PDF" });
    expect(open.getAttribute("href")).toBe(paths.reader(W, VERSION, { span: SPAN }));
    fireEvent.click(open);
    await waitFor(() => expect(currentLocation()).toBe(paths.reader(W, VERSION, { span: SPAN })));
  });

  it("says a structural link restates a record and has nothing to review", async () => {
    const api = fakeApi({
      ...base,
      [SCENE]: { body: testScene() },
      [EVIDENCE]: { body: { projection_version: 3, items: [], missing: [] } },
    });
    renderApp(`/w/${W}/map?node=${ALPHA}&edge=${id(1104)}`, api);
    const inspector = await screen.findByRole("region", { name: "Link details" });
    expect(within(inspector).getByText(/This link restates a record of the paper/)).toBeTruthy();
  });

  it("keeps the engine mounted, and the graph it draws, while the selection changes", async () => {
    const api = fakeApi({
      ...base,
      [SCENE]: { body: testScene() },
      [EVIDENCE]: { body: citesEvidence },
    });
    renderApp(`/w/${W}/map`, api);

    const stage = await screen.findByTestId("research-scene", {}, ENGINE_LOAD);
    fireEvent.click(screen.getByRole("button", { name: "Scene node: Alpha world model" }));
    await waitFor(() => expect(currentLocation()).toContain(`node=${ALPHA}`));
    expect(await screen.findByRole("region", { name: "Paper details" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: `Scene link: ${CITES}` }));
    await waitFor(() => expect(currentLocation()).toContain(`edge=${CITES}`));
    fireEvent.click(screen.getByRole("button", { name: "Scene node: Gamma diffusion" }));
    await waitFor(() => expect(currentLocation()).toContain(`node=${GAMMA}`));

    expect(screen.getByTestId("research-scene")).toBe(stage);
    expect(engine.mounts).toBe(1);
    expect(engine.graphs.size).toBe(1);
  });

  it("clears the selection on a click in empty space", async () => {
    const api = fakeApi({ ...base, [SCENE]: { body: testScene() } });
    renderApp(`/w/${W}/map`, api);

    await screen.findByTestId("research-scene", {}, ENGINE_LOAD);
    fireEvent.click(screen.getByRole("button", { name: "Scene node: Alpha world model" }));
    await waitFor(() => expect(currentLocation()).toContain(`node=${ALPHA}`));
    fireEvent.click(screen.getByRole("button", { name: "Scene background" }));

    await waitFor(() => expect(currentLocation()).not.toContain("node="));
    expect(screen.queryByRole("region", { name: "Paper details" })).toBeNull();
  });

  it("captions the semantic view with what its positions reflect", async () => {
    const api = fakeApi({
      ...base,
      [SCENE]: { body: testScene() },
      [SEMANTIC]: {
        body: semanticLayout({
          basis: "lexical",
          embedder: "hashing-v1",
          explained_variance: [0.2, 0.1, 0.05],
          papers_total: 3,
          points: [
            { paper_id: id(11), x: 0.4, y: 0.1, z: -0.2 },
            { paper_id: id(12), x: -0.3, y: 0.2, z: 0.1 },
          ],
        }),
      },
    });
    renderApp(`/w/${W}/map?view=semantic`, api);

    expect(
      await screen.findByText(
        "Positions reflect shared words (feature-hashing embedder), not meaning.",
      ),
    ).toBeTruthy();
    expect(screen.getByText(/2 of 3 papers placed/)).toBeTruthy();
    expect(screen.getByText(/keep 35% of the variation/)).toBeTruthy();
    const stage = await screen.findByTestId("research-scene", {}, ENGINE_LOAD);
    expect(stage.getAttribute("data-layout")).toBe("semantic");
  });

  it("falls back to the galaxy when semantic positions were skipped, and says why", async () => {
    const api = fakeApi({
      ...base,
      [SCENE]: { body: testScene() },
      [SEMANTIC]: {
        body: semanticLayout({ points: [], papers_total: 1, skipped: "too few papers" }),
      },
    });
    renderApp(`/w/${W}/map?view=semantic`, api);

    expect(
      await screen.findByText(
        "Semantic positions are not available: too few papers. The galaxy layout is shown instead.",
      ),
    ).toBeTruthy();
    const stage = await screen.findByTestId("research-scene", {}, ENGINE_LOAD);
    expect(stage.getAttribute("data-layout")).toBe("galaxy");
  });

  it("lists the same nodes and links in a table whose rows select", async () => {
    const api = fakeApi({
      ...base,
      [SCENE]: { body: testScene() },
      [EVIDENCE]: { body: { projection_version: 3, items: [], missing: [] } },
    });
    renderApp(`/w/${W}/map?display=table`, api);

    const nodes = await screen.findByRole("table", { name: "Nodes of the map" });
    expect(within(nodes).getAllByRole("row")).toHaveLength(6);
    fireEvent.click(within(nodes).getByRole("button", { name: "Beta video prediction" }));
    await waitFor(() => expect(currentLocation()).toContain(`node=${BETA}`));
    const selected = within(nodes)
      .getByRole("button", { name: "Beta video prediction" })
      .closest("tr");
    expect(selected?.getAttribute("data-selected")).toBe("true");
    const inspector = screen.getByRole("region", { name: "Paper details" });
    expect(within(inspector).getByText(/This paper has been retracted/)).toBeTruthy();

    fireEvent.click(screen.getByRole("tab", { name: /Links/ }));
    const links = screen.getByRole("table", { name: "Links of the map" });
    const row = within(links)
      .getAllByRole("row")
      .find((candidate) => within(candidate).queryByRole("button", { name: /proposes/ }));
    fireEvent.click(within(row!).getByRole("button", { name: /proposes/ }));
    await waitFor(() => expect(currentLocation()).toContain(`edge=${PROPOSES}`));
    expect(screen.getByRole("region", { name: "Link details" })).toBeTruthy();
    // The table never loads the 3D engine.
    expect(engine.mounts).toBe(0);
  });

  it("offers the table, and says why, when the browser cannot draw", async () => {
    allowWebGL(false);
    resetWebGLCheck();
    const api = fakeApi({ ...base, [SCENE]: { body: testScene() } });
    renderApp(`/w/${W}/map`, api);

    expect(await screen.findByRole("table", { name: "Nodes of the map" })).toBeTruthy();
    expect(screen.getByText(/This browser cannot draw the map in 3D/)).toBeTruthy();
    const display = screen.getByRole("radiogroup", { name: "Display" });
    expect(within(display).queryByRole("radio", { name: "3D" })).toBeNull();
    expect(engine.mounts).toBe(0);
  });

  it("says when the map is cut short, and grows it around a node on request", async () => {
    const full = testScene();
    const byId = (nodeId: string) => full.nodes.find((node) => node.id === nodeId)!;
    const edgeById = (edgeId: string) => full.edges.find((line) => line.id === edgeId)!;
    const slice = graphScene({
      nodes: [byId(ALPHA), byId(BETA)],
      edges: [edgeById(CITES)],
      truncated: true,
      total_nodes: 40,
      total_edges: 90,
    });
    const around = graphScene({
      nodes: [byId(ALPHA), byId(GAMMA)],
      edges: [edgeById(PROPOSES)],
      focus_node_id: ALPHA,
      total_nodes: 2,
      total_edges: 1,
    });
    const api = fakeApi({
      ...base,
      [SCENE]: ({ url }) => ({ body: url.searchParams.get("focus_node_id") ? around : slice }),
    });
    renderApp(`/w/${W}/map?node=${ALPHA}`, api);

    expect(
      await screen.findByText(/Showing the 2 most connected of 40 nodes/, {}, ENGINE_LOAD),
    ).toBeTruthy();
    await screen.findByTestId("research-scene", {}, ENGINE_LOAD);
    expect(screen.queryByRole("button", { name: "Scene node: Gamma diffusion" })).toBeNull();

    const inspector = screen.getByRole("region", { name: "Paper details" });
    fireEvent.click(within(inspector).getByRole("button", { name: "Load neighbourhood" }));

    expect(await screen.findByRole("button", { name: "Scene node: Gamma diffusion" })).toBeTruthy();
    const focused = api
      .callsTo(SCENE)
      .find((call) => call.url.searchParams.get("focus_node_id") === ALPHA);
    expect(focused?.url.searchParams.get("depth")).toBe("2");
    expect(screen.getByText(/\(1 neighbourhood loaded\)/)).toBeTruthy();
    expect(screen.getByRole("button", { name: `Scene link: ${PROPOSES}` })).toBeTruthy();
    // The merged graph is drawn by the same engine, not a new one.
    expect(engine.mounts).toBe(1);
  });

  it("explains an unbuilt graph instead of drawing an empty space", async () => {
    const api = fakeApi({
      ...base,
      [SCENE]: {
        status: 404,
        body: {
          type: "about:blank",
          title: "Not found",
          status: 404,
          detail: "the knowledge graph has not been built",
          code: "not_found",
        },
      },
    });
    renderApp(`/w/${W}/map`, api);

    expect(await screen.findByText("The knowledge graph has not been built yet")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Add papers" }).getAttribute("href")).toBe(
      paths.library(W),
    );
    expect(engine.mounts).toBe(0);
  });
});
