import type {
  SceneHandle,
  SceneLayoutMode,
  SceneLayoutState,
  SceneNode,
  Vec3,
} from "@research/scene";
import { kindStyle } from "@research/scene/styles";
import { Button, Dialog, EmptyState, SheetContent, cn } from "@research/ui";
import { Network, Orbit, ScanSearch } from "lucide-react";
import {
  Suspense,
  lazy,
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";

import { useProjects } from "../projects/hooks";
import { ApiError, errorMessage } from "../../lib/api";
import { formatCount, plural, predicateLabel } from "../../lib/format";
import { paths } from "../../routes";
import { buildEvidenceCanvas, evidenceRequest, isEvidenceNode } from "./evidenceCanvas";
import { FilterRail } from "./FilterRail";
import { facets as facetsOf, visibleSets } from "./filters";
import {
  createStatsStore,
  hasWebGL,
  useEdgeEvidence,
  useGraphScene,
  useMapPreferences,
  useElementHeight,
  useMediaQuery,
  useNeighbourhoods,
  useSemanticLayout,
  type SceneParams,
} from "./hooks";
import { CornerBrackets, HudLabel, HudPanel } from "./hud";
import { Inspector } from "./Inspector";
import { nodeLink } from "./links";
import { MapLoading } from "./MapLoading";
import { MapNote, SemanticCaption, StatsReadout } from "./MapNotes";
import { MapTable } from "./MapTable";
import { MapToolbar } from "./MapToolbar";
import { communityLevels, mergeScenes, otherEnd, toMapGraph, type MapGraph } from "./model";
import { NodeSearch } from "./NodeSearch";
import { shortestPath } from "./pathfinding";
import { VIEW_OPTIONS } from "./views";
import {
  filterKey,
  filtersFromKey,
  parseMapState,
  serializeMapState,
  type MapDisplay,
  type MapState,
  type MapView,
} from "./urlState";

// three.js and the renderer load with the first map drawn, not with the page.
const MapCanvas = lazy(() => import("./MapCanvas"));

const NO_IDS: readonly string[] = [];

function isTyping(target: EventTarget | null): boolean {
  return (
    target instanceof HTMLElement &&
    (target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName))
  );
}

/** The view's name in sentences, for the canvas description. */
function viewName(view: MapView): string {
  return VIEW_OPTIONS.find((option) => option.value === view)?.label ?? view;
}

/** What the selection is, said in one sentence for assistive technology. */
function describeSelection(graph: MapGraph, state: MapState): string {
  const name = (id: string) => graph.sceneNodes.get(id)?.label ?? "a node";
  if (state.edge) {
    const edge = graph.edges.get(state.edge);
    if (edge) {
      return `Selected link: ${name(edge.source)} ${predicateLabel(edge.predicate)} ${name(edge.target)}; ${plural(edge.weight, "statement")}, ${plural(edge.evidence_count, "evidence span")}.`;
    }
  }
  if (state.node && !isEvidenceNode(state.node)) {
    const node = graph.nodes.get(state.node);
    const drawn = graph.sceneNodes.get(state.node);
    if (node && drawn) {
      const year = node.year ?? node.first_year;
      return `Selected ${kindStyle(drawn.kind).label.toLowerCase()}: ${node.label}${year ? `, ${year}` : ""}; ${plural(node.degree, "link")}.`;
    }
  }
  if (state.node && isEvidenceNode(state.node)) return "Selected an evidence span.";
  return "";
}

/**
 * The research map: the knowledge graph as a navigable space. A view of records the other
 * pages already show (architecture charter §2); positions are layouts, never findings, and every
 * link opens to the statements and passages it stands for.
 */
export function MapPage() {
  const { workspaceId = "" } = useParams();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const state = useMemo(() => parseMapState(params), [params]);
  const preferences = useMapPreferences();
  const wide = useMediaQuery("(min-width: 1024px)");
  const [canDraw] = useState(hasWebGL);
  const projects = useProjects(workspaceId);
  const display: MapDisplay = canDraw ? state.display : "table";

  // The URL as this page last wrote it. One event may update it twice (a click on empty space
  // clears the node, then the edge); react-router's functional update reads the parameters of
  // the last render, so the second write would restore what the first one cleared.
  const written = useRef({ params, setParams });
  useLayoutEffect(() => {
    written.current = { params, setParams };
  }, [params, setParams]);
  const update = useCallback((patch: Partial<MapState>, options: { push?: boolean } = {}) => {
    const next = serializeMapState({ ...parseMapState(written.current.params), ...patch });
    written.current = { ...written.current, params: next };
    written.current.setParams(next, { replace: !options.push });
  }, []);

  // ------------------------------------------------------------------ the graph
  const sceneParams = useMemo<SceneParams>(
    () => ({ project: state.project, grain: state.grain, limit: state.limit }),
    [state.project, state.grain, state.limit],
  );
  const sceneKey = `${workspaceId}|${state.project ?? ""}|${state.grain}|${state.limit}`;
  const scene = useGraphScene(workspaceId, sceneParams);

  // Neighbourhoods loaded on demand belong to one set of server parameters.
  const [expanded, setExpanded] = useState<{ key: string; ids: readonly string[] }>({
    key: sceneKey,
    ids: NO_IDS,
  });
  const expandedIds = expanded.key === sceneKey ? expanded.ids : NO_IDS;

  const neighbourhoods = useNeighbourhoods(workspaceId, sceneParams, expandedIds);
  const expand = useCallback(
    (nodeId: string) =>
      setExpanded((current) => {
        const ids = current.key === sceneKey ? current.ids : NO_IDS;
        return ids.includes(nodeId) ? current : { key: sceneKey, ids: [...ids, nodeId] };
      }),
    [sceneKey],
  );

  const merged = useMemo(
    () => (scene.data ? mergeScenes(scene.data, neighbourhoods.scenes) : null),
    [scene.data, neighbourhoods.scenes],
  );
  const levels = useMemo(() => communityLevels(merged?.communities ?? []), [merged]);
  const level =
    state.level !== null && levels.includes(state.level) ? state.level : (levels.at(-1) ?? null);
  const graph = useMemo(() => (merged ? toMapGraph(merged, level) : null), [merged, level]);
  const levelSizes = useMemo(() => {
    const sizes: Record<number, number> = {};
    for (const community of merged?.communities ?? []) {
      sizes[community.level] = (sizes[community.level] ?? 0) + 1;
    }
    return sizes;
  }, [merged]);

  // A link may name a node the loaded map does not hold (one the slice left out, or a record
  // folded into its paper). Its neighbourhood is loaded and kept with the others, so selecting
  // something inside it later does not drop it; the page then selects what the API anchored the
  // node to. Nothing is asked for while other neighbourhoods are still arriving: the node may be
  // in one of them.
  const unresolved =
    graph && state.node && !isEvidenceNode(state.node) && !graph.nodes.has(state.node)
      ? state.node
      : null;
  const arriving = neighbourhoods.pending.length > 0;
  if (unresolved && !arriving && !expandedIds.includes(unresolved)) {
    // State adjusted while rendering rather than in an effect (react.dev, "You might not need an
    // effect"): React renders again at once, and the guard makes it happen once per node.
    setExpanded({ key: sceneKey, ids: [...expandedIds, unresolved] });
  }
  const anchoredTo = unresolved ? neighbourhoods.anchors[unresolved] : undefined;
  useEffect(() => {
    if (unresolved && anchoredTo && anchoredTo !== unresolved && graph?.nodes.has(anchoredTo)) {
      update({ node: anchoredTo });
    }
  }, [unresolved, anchoredTo, graph, update]);
  const linkedNodeMissing = unresolved !== null && neighbourhoods.missing.includes(unresolved);

  // ------------------------------------------------------------------- filters
  const [labelText, setLabelText] = useState("");
  // Keyed by the filter fields only, so selecting something does not rebuild the visible sets.
  const key = filterKey(state, labelText);
  const filters = useMemo(() => filtersFromKey(key), [key]);
  const visible = useMemo(() => (graph ? visibleSets(graph, filters) : null), [graph, filters]);
  const facets = useMemo(() => (graph ? facetsOf(graph) : null), [graph]);

  // ------------------------------------------------------------- semantic map
  const semantic = useSemanticLayout(workspaceId, state.project, state.view === "semantic");
  const anchors = useMemo(() => {
    if (!graph || !semantic.data?.points.length) return null;
    const paperNodes = new Map<string, string>();
    for (const node of graph.nodes.values()) {
      if (node.node_type === "paper") paperNodes.set(node.canonical_id, node.id);
    }
    const positions = new Map<string, Vec3>();
    for (const point of semantic.data.points) {
      const id = paperNodes.get(point.paper_id);
      if (id) positions.set(id, [point.x, point.y, point.z]);
    }
    return positions.size ? positions : null;
  }, [graph, semantic.data]);

  // ---------------------------------------------------------- evidence canvas
  const evidenceFocus =
    state.view === "evidence" && graph
      ? ([state.focus, state.node].find((id) => !!id && graph.nodes.has(id)) ?? null)
      : null;
  const evidenceIds = useMemo(
    () => (graph && evidenceFocus ? evidenceRequest(graph, evidenceFocus) : []),
    [graph, evidenceFocus],
  );
  const evidence = useEdgeEvidence(workspaceId, state.project, evidenceIds);
  const canvas = useMemo(
    () =>
      state.view === "evidence" && graph
        ? buildEvidenceCanvas(graph, evidenceFocus, evidence.data)
        : null,
    [state.view, graph, evidenceFocus, evidence.data],
  );

  // ---------------------------------------------------------------- the scene
  const drawn = state.view === "evidence" ? canvas?.scene : graph?.scene;
  const layout: SceneLayoutMode =
    state.view === "evidence"
      ? "relations"
      : state.view === "semantic" && !anchors
        ? "galaxy"
        : state.view;
  const focusNodeId =
    state.view === "evidence" ? evidenceFocus : state.view === "relations" ? state.focus : null;
  const path = useMemo(
    () =>
      graph && visible && state.node && state.target && state.view !== "evidence"
        ? shortestPath(
            graph.scene.edges,
            visible.nodeIds,
            visible.edgeIds,
            state.node,
            state.target,
          )
        : null,
    [graph, visible, state.node, state.target, state.view],
  );
  const highlight = useMemo(
    () => (path ? { nodeIds: new Set(path.nodeIds), edgeIds: new Set(path.edgeIds) } : null),
    [path],
  );

  const sceneRef = useRef<SceneHandle>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const [statsStore] = useState(createStatsStore);
  // The first layout starts as soon as the engine mounts.
  const [layoutState, setLayoutState] = useState<SceneLayoutState>("computing");
  const [filtersOpen, setFiltersOpen] = useState(false);
  const helpId = useId();
  // The panels over the canvas, measured so the camera centres the map in the space they leave.
  const [topBar, setTopBar] = useState<HTMLDivElement | null>(null);
  const [sheet, setSheet] = useState<HTMLDivElement | null>(null);
  const topHeight = useElementHeight(topBar);
  const sheetHeight = useElementHeight(sheet);

  // --------------------------------------------------------------- selection
  const selectNode = useCallback(
    (nodeId: string | null) => {
      if (nodeId === null) update({ node: null, edge: null, target: null });
      else update({ node: nodeId, edge: null });
    },
    [update],
  );
  const selectEdge = useCallback(
    (edgeId: string | null) => {
      if (edgeId === null) {
        update({ edge: null });
        return;
      }
      // A line from a neighbour to a quoted span stands for the statement the span supports.
      update({ edge: canvas?.links.get(edgeId) ?? edgeId });
    },
    [update, canvas],
  );
  const flyTo = useCallback((nodeId: string) => sceneRef.current?.flyTo(nodeId), []);
  const pick = useCallback(
    (node: SceneNode) => {
      selectNode(node.id);
      // The camera moves once the scene has the selection; a frame later is enough.
      requestAnimationFrame(() => sceneRef.current?.flyTo(node.id));
    },
    [selectNode],
  );
  const setView = useCallback(
    (view: MapView) => {
      const selected = state.node && !isEvidenceNode(state.node) ? state.node : null;
      // The evidence canvas stays on its node while a person explores what is around it; the
      // relations view keeps a centre it was given and otherwise follows the selection.
      const focus =
        view === "evidence" ? (state.focus ?? selected) : view === "relations" ? state.focus : null;
      // A quoted span exists only on the evidence canvas; leaving it leaves the span behind.
      const node =
        view !== "evidence" && state.node && isEvidenceNode(state.node) ? null : state.node;
      update({ view, focus, node }, { push: true });
    },
    [state.focus, state.node, update],
  );

  // A link that opens on a selected node flies to it once the first layout settles (except in
  // the relations view, which already puts the focus in the middle).
  const openedOn = useRef(state.node);
  useEffect(() => {
    const node = openedOn.current;
    if (!node || layoutState !== "ready" || display === "table") return;
    if (state.view === "relations" || state.view === "evidence") return;
    // A person who already chose something else has moved on from the link they opened.
    if (state.node !== node) {
      openedOn.current = null;
      return;
    }
    // Nodes glide into a new layout for about a second and a half; fly once they are there.
    const timer = window.setTimeout(
      () => {
        openedOn.current = null;
        sceneRef.current?.flyTo(node);
      },
      preferences.reducedMotion ? 0 : 1500,
    );
    return () => window.clearTimeout(timer);
  }, [layoutState, display, state.view, state.node, preferences.reducedMotion]);

  // "/" finds a node from anywhere on the page.
  useEffect(() => {
    function onKey(event: globalThis.KeyboardEvent) {
      if (event.key !== "/" || event.ctrlKey || event.metaKey || isTyping(event.target)) return;
      event.preventDefault();
      searchRef.current?.focus();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // n / p walk through the neighbours of the node selected when the walk began.
  const walk = useRef<{ list: string[]; index: number } | null>(null);
  function neighbours(nodeId: string): string[] {
    if (!graph) return [];
    const seen = new Set<string>();
    for (const edgeId of graph.incident.get(nodeId) ?? []) {
      if (visible?.edgeIds && !visible.edgeIds.has(edgeId)) continue;
      const edge = graph.edges.get(edgeId);
      if (edge) seen.add(otherEnd(edge, nodeId));
    }
    return [...seen];
  }
  function step(direction: 1 | -1) {
    if (!state.node || isEvidenceNode(state.node)) return;
    const current = walk.current;
    const continuing = current && current.list[current.index] === state.node;
    const list = continuing ? current.list : neighbours(state.node);
    if (list.length === 0) return;
    const index = continuing
      ? (current.index + direction + list.length) % list.length
      : direction === 1
        ? 0
        : list.length - 1;
    walk.current = { list, index };
    const next = list[index]!;
    selectNode(next);
    if (display !== "table") sceneRef.current?.flyTo(next);
  }

  function onStageKey(event: KeyboardEvent<HTMLDivElement>) {
    if (isTyping(event.target) || event.ctrlKey || event.metaKey || event.altKey) return;
    switch (event.key) {
      case "Escape":
        selectNode(null);
        break;
      case "f":
        if (state.node) sceneRef.current?.flyTo(state.node);
        break;
      case "r":
        sceneRef.current?.resetView();
        break;
      case "+":
      case "=":
        sceneRef.current?.zoom(1);
        break;
      case "-":
      case "_":
        sceneRef.current?.zoom(-1);
        break;
      case "n":
        step(1);
        break;
      case "p":
        step(-1);
        break;
      case "Enter": {
        const node = state.node ? graph?.nodes.get(state.node) : undefined;
        const link = node ? nodeLink(workspaceId, node) : null;
        if (!link) return;
        void navigate(link.to);
        break;
      }
      default:
        return;
    }
    event.preventDefault();
  }

  // ------------------------------------------------------------------ render
  if (scene.isPending) {
    return (
      <MapFrame>
        <MapLoading message="Charting the knowledge graph" />
      </MapFrame>
    );
  }
  if (scene.isError) {
    const notBuilt = scene.error instanceof ApiError && scene.error.status === 404;
    return (
      <MapFrame>
        <div className="absolute inset-0 grid place-items-center p-6">
          {notBuilt ? (
            <EmptyState
              title="The knowledge graph has not been built yet"
              icon={Network}
              action={
                <div className="flex flex-wrap justify-center gap-2">
                  <Button asChild size="sm" variant="primary">
                    <Link to={paths.library(workspaceId)}>Add papers</Link>
                  </Button>
                  <Button asChild size="sm">
                    <Link to={paths.ingestion(workspaceId)}>See ingestion</Link>
                  </Button>
                </div>
              }
            >
              <p>
                The map draws the graph built from ingested papers. It appears as papers finish
                ingestion.
              </p>
            </EmptyState>
          ) : (
            <EmptyState
              title="The map could not be loaded"
              icon={Network}
              action={
                <Button size="sm" onClick={() => void scene.refetch()}>
                  Try again
                </Button>
              }
            >
              <p>{errorMessage(scene.error)}</p>
            </EmptyState>
          )}
        </div>
      </MapFrame>
    );
  }
  if (!graph || !visible || !facets || !drawn) return <MapFrame />;
  if (graph.scene.nodes.length === 0) {
    return (
      <MapFrame>
        <div className="absolute inset-0 grid place-items-center p-6">
          <EmptyState title="Nothing to map yet" icon={Orbit}>
            <p>
              {state.project
                ? "No paper of this project is in the knowledge graph yet."
                : "The knowledge graph has no papers or entities yet."}
            </p>
          </EmptyState>
        </div>
      </MapFrame>
    );
  }

  const evidenceView = state.view === "evidence";
  const showsCanvas = display !== "table";
  const nodesTotal = graph.scene.nodes.length;
  const edgesTotal = graph.scene.edges.length;
  const ariaLabel = `${viewName(state.view)} view of the research map: ${formatCount(evidenceView ? drawn.nodes.length : visible.nodeCount)} nodes and ${formatCount(evidenceView ? drawn.edges.length : visible.edgeCount)} links${evidenceView ? "" : visible.nodeIds ? ", filtered" : ""}. The table view lists the same nodes and links, and the inspector describes the selection.`;
  // Open only when the selection names something the inspector can show: a link or node of the
  // loaded map, or a quoted span of the evidence canvas. An identifier left in the URL (a span
  // after leaving the canvas, a link outside a new project scope) must not open an empty panel.
  const inspectorOpen =
    !!graph &&
    ((!!state.edge && graph.edges.has(state.edge)) ||
      (!!state.node &&
        (isEvidenceNode(state.node)
          ? !!canvas?.quotes.has(state.node)
          : graph.nodes.has(state.node))));
  // Padding, rail and inspector widths match the classes below (p-3, w-64, w-[22rem], gap-3).
  const viewInsets = wide
    ? { top: topHeight + 24, left: 280, right: inspectorOpen ? 376 : 12, bottom: 56 }
    : { top: topHeight + 24, bottom: inspectorOpen ? sheetHeight + 24 : 56 };
  const filterRail = (
    <FilterRail
      state={{ ...state, level }}
      facets={facets}
      levels={levels}
      levelSizes={levelSizes}
      communityIndexStale={merged?.community_index_stale ?? false}
      projects={projects.data?.items ?? []}
      labelText={labelText}
      onLabelText={setLabelText}
      onChange={(patch) => update(patch)}
    />
  );
  const inspector = (
    <Inspector
      workspaceId={workspaceId}
      graph={graph}
      state={state}
      canvas={canvas}
      visibleNodes={visible.nodeIds}
      path={path}
      truncated={!!merged?.truncated}
      loadingNeighbourhood={!!state.node && neighbourhoods.pending.includes(state.node)}
      onSelectNode={selectNode}
      onSelectEdge={selectEdge}
      onChange={(patch) => update(patch, { push: patch.view !== undefined })}
      onFlyTo={flyTo}
      onLoadNeighbourhood={expand}
      onClose={() => update({ node: null, edge: null, target: null })}
    />
  );

  return (
    <MapFrame>
      <p aria-live="polite" className="sr-only">
        {describeSelection(graph, state)}
      </p>

      {/* The stage: the canvas, and the keys that steer it. Panels float above it. */}
      <div
        tabIndex={0}
        role="group"
        aria-label="Map. Keyboard: Escape clears, f flies to the selection, r frames all, plus and minus zoom, n and p step through linked nodes, Enter opens the page."
        aria-describedby={helpId}
        onKeyDown={onStageKey}
        className="absolute inset-0 outline-none focus-visible:shadow-[inset_0_0_0_2px_rgba(125,211,252,0.55)]"
      >
        {showsCanvas ? (
          <Suspense fallback={<MapLoading message="Starting the 3D engine" />}>
            <MapCanvas
              sceneRef={sceneRef}
              graph={drawn}
              layout={layout}
              dimensions={display === "2d" ? 2 : 3}
              anchors={layout === "semantic" ? anchors : null}
              focusNodeId={focusNodeId}
              visibleNodeIds={evidenceView ? null : visible.nodeIds}
              visibleEdgeIds={evidenceView ? null : visible.edgeIds}
              selectedNodeId={state.node}
              selectedEdgeId={state.edge}
              highlight={highlight}
              onSelectNode={selectNode}
              onSelectEdge={selectEdge}
              onLayoutState={setLayoutState}
              onStats={statsStore.set}
              reducedMotion={preferences.reducedMotion}
              highContrast={preferences.highContrast}
              quality={preferences.quality}
              viewInsets={viewInsets}
              ariaLabel={ariaLabel}
            />
          </Suspense>
        ) : null}
      </div>
      <p id={helpId} className="sr-only">
        The map is a picture of the graph; the table view and the inspector give the same
        information as text.
      </p>
      {showsCanvas ? <CornerBrackets /> : null}

      <div className="pointer-events-none absolute inset-0 z-10 flex flex-col gap-3 p-3">
        <div ref={setTopBar} className="flex gap-3">
          {wide ? (
            <HudPanel className="pointer-events-auto flex w-64 shrink-0 items-center gap-2.5 px-3 py-2">
              <MapTitle build={merged?.projection_version ?? null} grain={state.grain} />
            </HudPanel>
          ) : null}
          <HudPanel className="pointer-events-auto flex min-w-0 flex-1 flex-wrap items-center gap-x-3 gap-y-2 px-2.5 py-2">
            {/* Phones keep the canvas: the build is in the readout below. */}
            {wide ? null : <h1 className="sr-only">Research map</h1>}
            <div className="min-w-0 flex-1">
              <MapToolbar
                view={state.view}
                display={display}
                nodes={graph.scene.nodes}
                preferences={preferences}
                searchRef={searchRef}
                canDraw={canDraw}
                onView={setView}
                onDisplay={(next) => update({ display: next }, { push: true })}
                onPick={pick}
                onOpenFilters={() => setFiltersOpen(true)}
              />
            </div>
          </HudPanel>
        </div>

        <div className="flex min-h-0 flex-1 gap-3">
          {wide ? (
            <HudPanel
              aria-label="Filters"
              role="region"
              className="pointer-events-auto w-64 shrink-0 overflow-y-auto"
            >
              {filterRail}
            </HudPanel>
          ) : null}

          <div className="relative flex min-w-0 flex-1 flex-col">
            {display === "table" ? (
              <HudPanel className="pointer-events-auto min-h-0 flex-1 p-3">
                <MapTable
                  graph={graph}
                  visibleNodes={visible.nodeIds}
                  visibleEdges={visible.edgeIds}
                  selectedNodeId={state.node}
                  selectedEdgeId={state.edge}
                  onSelectNode={selectNode}
                  onSelectEdge={selectEdge}
                />
              </HudPanel>
            ) : (
              <div className="flex-1" />
            )}

            {showsCanvas && layoutState === "computing" ? (
              <p
                role="status"
                className="absolute top-0 left-1/2 m-0 -translate-x-1/2 rounded-full border border-[#7dd3fc]/25 bg-[#0a1020]/80 px-3 py-1 font-mono text-[0.6875rem] tracking-[0.16em] text-[#cfe9ff] uppercase backdrop-blur"
              >
                Computing layout…
              </p>
            ) : null}

            {evidenceView && !evidenceFocus && showsCanvas ? (
              <div className="pointer-events-none absolute inset-0 grid place-items-center">
                <HudPanel className="pointer-events-auto grid w-[min(26rem,100%)] gap-3 p-5 text-center">
                  <ScanSearch aria-hidden="true" className="mx-auto size-6 text-[#7dd3fc]" />
                  <p className="m-0 text-[0.9375rem] font-semibold text-[#f4f7fc]">
                    Choose a node to see its evidence
                  </p>
                  <p className="m-0 text-[0.8125rem] text-[#9aa6bd]">
                    The canvas shows a node, the nodes it links to and the passages each link was
                    read from.
                  </p>
                  <NodeSearch
                    nodes={graph.scene.nodes}
                    label="Choose a node for the evidence canvas"
                    placeholder="Find a paper, method, dataset…"
                    onPick={(node) => update({ node: node.id, focus: node.id, edge: null })}
                  />
                </HudPanel>
              </div>
            ) : null}

            <div className="mt-auto flex flex-col items-start gap-2 pt-3">
              {canDraw ? null : (
                <MapNote tone="warning">
                  This browser cannot draw the map in 3D (WebGL is off or unavailable). The table
                  lists the same nodes and links, and the inspector works as usual.
                </MapNote>
              )}
              {state.view === "semantic" && semantic.data && anchors ? (
                <SemanticCaption layout={semantic.data} />
              ) : null}
              {state.view === "semantic" && semantic.data && !anchors ? (
                <MapNote tone="warning">
                  Semantic positions are not available
                  {semantic.data.skipped ? `: ${semantic.data.skipped}` : ""}. The galaxy layout is
                  shown instead.
                </MapNote>
              ) : null}
              {state.view === "semantic" && semantic.isError ? (
                <MapNote tone="warning">
                  Semantic positions could not be loaded: {errorMessage(semantic.error)}. The galaxy
                  layout is shown instead.
                </MapNote>
              ) : null}
              {evidenceView && evidenceFocus && evidence.isPending && evidenceIds.length ? (
                <MapNote>Loading the passages behind each link…</MapNote>
              ) : null}
              {merged?.truncated ? (
                <MapNote>
                  Showing the {formatCount(scene.data.nodes.length)} most connected of{" "}
                  {formatCount(scene.data.total_nodes)} nodes. Select a node and load its
                  neighbourhood to grow the map
                  {neighbourhoods.scenes.length
                    ? ` (${plural(neighbourhoods.scenes.length, "neighbourhood")} loaded)`
                    : ""}
                  .
                </MapNote>
              ) : null}
              {linkedNodeMissing ? (
                <MapNote tone="warning" onDismiss={() => update({ node: null })}>
                  The node in this link is not in the graph, or not in the papers in scope.
                </MapNote>
              ) : null}
              <div className="flex w-full justify-end">
                <StatsReadout
                  store={statsStore}
                  build={merged?.projection_version ?? null}
                  nodes={{
                    shown: evidenceView ? drawn.nodes.length : visible.nodeCount,
                    total: evidenceView ? drawn.nodes.length : nodesTotal,
                  }}
                  edges={{
                    shown: evidenceView ? drawn.edges.length : visible.edgeCount,
                    total: evidenceView ? drawn.edges.length : edgesTotal,
                  }}
                />
              </div>
            </div>
          </div>

          {wide && inspectorOpen ? (
            <HudPanel className="pointer-events-auto flex w-[22rem] shrink-0 flex-col overflow-hidden">
              {inspector}
            </HudPanel>
          ) : null}
        </div>
      </div>

      {!wide && inspectorOpen ? (
        <HudPanel
          ref={setSheet}
          className="absolute inset-x-3 bottom-3 z-20 flex max-h-[55%] flex-col overflow-hidden"
        >
          {inspector}
        </HudPanel>
      ) : null}

      {!wide ? (
        <Dialog open={filtersOpen} onOpenChange={setFiltersOpen}>
          <SheetContent title="Filters" side="left" className="dark w-80 bg-[#0a1020] text-fg">
            {filterRail}
          </SheetContent>
        </Dialog>
      ) : null}
    </MapFrame>
  );
}

function MapTitle({ build, grain }: { build: number | null; grain: MapState["grain"] }) {
  return (
    <div className="flex min-w-0 items-center gap-2.5">
      <span
        aria-hidden="true"
        className="grid size-8 shrink-0 place-items-center rounded-lg border border-[#7dd3fc]/30 bg-[#7dd3fc]/10 text-[#7dd3fc] shadow-[0_0_16px_-2px_rgba(125,211,252,0.45)]"
      >
        <Orbit className="size-4" />
      </span>
      <div className="min-w-0">
        <h1 className="m-0 text-[0.875rem] leading-tight font-semibold tracking-normal text-[#f4f7fc]">
          Research map
        </h1>
        <HudLabel className="mt-0.5 truncate">
          {build !== null ? `Graph build ${build}` : "Knowledge graph"}
          {grain === "records" ? " · all records" : ""}
        </HudLabel>
      </div>
    </div>
  );
}

/** The dark viewport that fills the page under the top bar, whatever the app theme. */
function MapFrame({ children }: { children?: ReactNode }) {
  return (
    <div
      className={cn(
        "dark relative isolate h-[calc(100dvh-3.5rem)] min-h-[32rem] overflow-hidden text-fg",
        "bg-[radial-gradient(ellipse_at_30%_20%,#0d1830_0%,#060912_55%,#04060c_100%)]",
      )}
    >
      {children}
    </div>
  );
}
