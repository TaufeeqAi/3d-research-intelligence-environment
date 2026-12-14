import {
  ResearchScene,
  generateSyntheticGraph,
  type SceneHandle,
  type SceneLayoutMode,
  type SceneLayoutState,
  type SceneQuality,
  type SceneStats,
} from "@research/scene";
import { useCallback, useMemo, useRef, useState, type ReactNode } from "react";
import { useSearchParams } from "react-router";

const LAYOUTS: readonly SceneLayoutMode[] = ["galaxy", "relations", "timeline", "semantic"];
const QUALITIES: readonly (SceneQuality | "auto")[] = ["auto", "high", "balanced", "low"];
const SIZES = [300, 1000, 2500, 5000, 8000];

function readNumber(value: string | null, fallback: number, min: number, max: number): number {
  const parsed = Number(value);
  return Number.isFinite(parsed) && value !== null
    ? Math.min(max, Math.max(min, parsed))
    : fallback;
}

function oneOf<T extends string>(value: string | null, options: readonly T[], fallback: T): T {
  return options.includes(value as T) ? (value as T) : fallback;
}

/**
 * Performance harness for the scene: a synthetic graph of any size, every rendering option in
 * the URL (so a measurement can be repeated exactly), and the numbers that matter on screen.
 * A tool for engineers, not a product page; the data is synthetic and labelled as such.
 */
export default function SceneLab() {
  const [params, setParams] = useSearchParams();
  const nodes = readNumber(params.get("nodes"), 5000, 1, 20000);
  const edgesPerNode = readNumber(params.get("edges"), 3, 0, 10);
  const groups = readNumber(params.get("groups"), Math.max(1, Math.round(nodes / 220)), 0, 200);
  const layout = oneOf(params.get("layout"), LAYOUTS, "galaxy");
  const quality = oneOf(params.get("quality"), QUALITIES, "auto");
  const dimensions = params.get("dimensions") === "2" ? 2 : 3;
  const reducedMotion = params.get("reducedMotion") === "1";
  const highContrast = params.get("highContrast") === "1";

  const graph = useMemo(
    () => generateSyntheticGraph({ nodes, edgesPerNode, groups, seed: 1 }),
    [nodes, edgesPerNode, groups],
  );
  // The semantic layout needs positions from outside; the harness makes up some, seeded, so
  // the mode can be measured. They mean nothing.
  const anchors = useMemo(() => {
    if (layout !== "semantic") return null;
    const map = new Map<string, readonly [number, number, number]>();
    graph.nodes.forEach((node, i) => {
      if (node.kind !== "paper") return;
      const g = Number(node.group?.slice(1) ?? 0);
      map.set(node.id, [
        Math.cos(g) * 10 + Math.sin(i) * 3,
        Math.sin(g * 1.7) * 6,
        Math.cos(i) * 3,
      ]);
    });
    return map;
  }, [graph, layout]);

  const [selected, setSelected] = useState<string | null>(null);
  const [stats, setStats] = useState<SceneStats | null>(null);
  const [layoutMs, setLayoutMs] = useState<number | null>(null);
  const layoutStarted = useRef(0);
  const scene = useRef<SceneHandle>(null);

  const onLayoutState = useCallback((state: SceneLayoutState) => {
    if (state === "computing") layoutStarted.current = performance.now();
    else if (layoutStarted.current) setLayoutMs(performance.now() - layoutStarted.current);
  }, []);

  const set = (key: string, value: string | null) => {
    const next = new URLSearchParams(params);
    if (value === null) next.delete(key);
    else next.set(key, value);
    setParams(next, { replace: true });
  };

  return (
    <div className="fixed inset-0 bg-[#060912] text-[#e8eef9]">
      <ResearchScene
        ref={scene}
        graph={graph}
        layout={layout}
        dimensions={dimensions}
        anchors={anchors}
        selectedNodeId={selected}
        onSelectNode={setSelected}
        onLayoutState={onLayoutState}
        onStats={setStats}
        quality={quality}
        reducedMotion={reducedMotion}
        highContrast={highContrast}
        ariaLabel={`Synthetic graph of ${graph.nodes.length} nodes and ${graph.edges.length} edges, for performance testing.`}
      />
      <aside
        aria-label="Scene lab controls"
        className="absolute top-3 left-3 grid w-64 gap-2 rounded-lg border border-white/10 bg-[#0b1020]/85 p-3 text-xs shadow-lg backdrop-blur"
      >
        <p className="m-0 text-[0.6875rem] font-semibold tracking-[0.14em] text-[#9aa6bd] uppercase">
          Scene lab · synthetic data
        </p>
        <Control label="Nodes">
          <select value={nodes} onChange={(e) => set("nodes", e.target.value)} className={SELECT}>
            {[...new Set([...SIZES, nodes])]
              .sort((a, b) => a - b)
              .map((n) => (
                <option key={n} value={n}>
                  {n.toLocaleString()}
                </option>
              ))}
          </select>
        </Control>
        <Control label="Edges per node">
          <select
            value={edgesPerNode}
            onChange={(e) => set("edges", e.target.value)}
            className={SELECT}
          >
            {[1, 2, 3, 4, 6].map((n) => (
              <option key={n} value={n}>
                {n}
              </option>
            ))}
          </select>
        </Control>
        <Control label="Layout">
          <select value={layout} onChange={(e) => set("layout", e.target.value)} className={SELECT}>
            {LAYOUTS.map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </select>
        </Control>
        <Control label="Quality">
          <select
            value={quality}
            onChange={(e) => set("quality", e.target.value)}
            className={SELECT}
          >
            {QUALITIES.map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </select>
        </Control>
        <div className="flex flex-wrap gap-x-3 gap-y-1">
          <Toggle
            label="2D"
            checked={dimensions === 2}
            onChange={(on) => set("dimensions", on ? "2" : null)}
          />
          <Toggle
            label="Reduced motion"
            checked={reducedMotion}
            onChange={(on) => set("reducedMotion", on ? "1" : null)}
          />
          <Toggle
            label="High contrast"
            checked={highContrast}
            onChange={(on) => set("highContrast", on ? "1" : null)}
          />
        </div>
        <div className="flex gap-2">
          <button type="button" className={BUTTON} onClick={() => scene.current?.resetView()}>
            Reset view
          </button>
          <button
            type="button"
            className={BUTTON}
            disabled={!selected}
            onClick={() => selected && scene.current?.flyTo(selected)}
          >
            Fly to selection
          </button>
        </div>
        <dl
          className="m-0 grid grid-cols-2 gap-x-3 gap-y-0.5 font-mono text-[0.6875rem]"
          aria-live="off"
        >
          <Metric name="fps" value={stats ? String(stats.fps) : "–"} />
          <Metric name="draw calls" value={stats ? String(stats.drawCalls) : "–"} />
          <Metric name="layout" value={layoutMs === null ? "–" : `${Math.round(layoutMs)} ms`} />
          <Metric name="quality" value={stats?.quality ?? "–"} />
          <Metric name="nodes" value={graph.nodes.length.toLocaleString()} />
          <Metric name="edges" value={graph.edges.length.toLocaleString()} />
        </dl>
      </aside>
    </div>
  );
}

const SELECT =
  "w-full rounded border border-white/15 bg-[#060912] px-1.5 py-1 text-xs text-[#e8eef9]";
const BUTTON =
  "rounded border border-white/15 bg-white/5 px-2 py-1 text-xs text-[#e8eef9] hover:bg-white/10 disabled:opacity-40";

function Control({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="grid grid-cols-[6.5rem_1fr] items-center gap-2">
      <span className="text-[#9aa6bd]">{label}</span>
      {children}
    </label>
  );
}

function Toggle({
  label,
  checked,
  onChange,
}: {
  label: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
}) {
  return (
    <label className="inline-flex items-center gap-1.5">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      {label}
    </label>
  );
}

function Metric({ name, value }: { name: string; value: string }) {
  return (
    <>
      <dt className="text-[#9aa6bd]">{name}</dt>
      <dd className="m-0 text-right">{value}</dd>
    </>
  );
}
