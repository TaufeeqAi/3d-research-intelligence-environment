import type { SceneNode } from "@research/scene";
import { Popover, PopoverContent, PopoverTrigger, cn } from "@research/ui";
import {
  Box,
  Clock,
  Keyboard,
  ListFilter,
  Network,
  Orbit,
  ScanSearch,
  Shapes,
  SlidersHorizontal,
  Square,
  Table2,
} from "lucide-react";
import type { Ref } from "react";

import type { MapPreferences, QualityPreference } from "./hooks";
import { Segmented } from "./hud";
import { NodeSearch } from "./NodeSearch";
import { VIEW_OPTIONS } from "./views";
import type { MapDisplay, MapView } from "./urlState";

const VIEW_ICONS: Record<MapView, typeof Orbit> = {
  galaxy: Orbit,
  relations: Network,
  timeline: Clock,
  semantic: Shapes,
  evidence: ScanSearch,
};

const iconButton =
  "inline-flex size-8 items-center justify-center rounded-lg border border-white/[0.09] bg-black/30 text-[#c3cad8] transition-colors hover:bg-white/[0.06] hover:text-[#e8eef9] focus-visible:ring-2 focus-visible:ring-[#7dd3fc]/70 focus-visible:outline-none data-[state=open]:bg-white/[0.08] [&_svg]:size-4";

const KEYBOARD_SHORTCUTS: readonly [string, string][] = [
  ["/", "Find a node"],
  ["Esc", "Clear the selection"],
  ["f", "Fly to the selected node"],
  ["r", "Frame the whole map"],
  ["+ / −", "Zoom in or out"],
  ["n / p", "Next or previous linked node"],
  ["Enter", "Open the selected node's page"],
];

export function MapToolbar({
  view,
  display,
  nodes,
  preferences,
  searchRef,
  canDraw,
  onView,
  onDisplay,
  onPick,
  onOpenFilters,
}: {
  view: MapView;
  display: MapDisplay;
  nodes: readonly SceneNode[];
  preferences: MapPreferences;
  searchRef: Ref<HTMLInputElement>;
  /** False when this browser cannot draw WebGL: only the table is offered. */
  canDraw: boolean;
  onView: (view: MapView) => void;
  onDisplay: (display: MapDisplay) => void;
  onPick: (node: SceneNode) => void;
  /** Opens the filters on narrow screens, where the rail is hidden. */
  onOpenFilters: () => void;
}) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <button
        type="button"
        onClick={onOpenFilters}
        className={cn(iconButton, "lg:hidden")}
        aria-label="Filters"
      >
        <ListFilter aria-hidden="true" />
      </button>
      <Segmented
        label="View"
        value={view}
        onChange={onView}
        options={VIEW_OPTIONS.map((option) => {
          const Icon = VIEW_ICONS[option.value];
          // Phones show icons alone; wide screens with room to spare show both.
          return {
            ...option,
            icon: <Icon aria-hidden="true" className="sm:hidden 2xl:block" />,
          };
        })}
        labelClassName="sr-only sm:not-sr-only"
        className="max-w-full overflow-x-auto"
      />
      <Segmented
        label="Display"
        value={display}
        onChange={onDisplay}
        options={[
          ...(canDraw
            ? [
                {
                  value: "3d" as const,
                  label: "3D",
                  icon: <Box aria-hidden="true" />,
                  title: "Space you can orbit",
                },
                {
                  value: "2d" as const,
                  label: "2D",
                  icon: <Square aria-hidden="true" />,
                  title: "The same layout from above",
                },
              ]
            : []),
          {
            value: "table" as const,
            label: "Table",
            icon: <Table2 aria-hidden="true" />,
            title: "Every visible node and link as rows",
          },
        ]}
        labelClassName="sr-only sm:not-sr-only"
      />
      <div className="ml-auto flex min-w-0 basis-full items-center gap-2 sm:basis-auto">
        <NodeSearch
          nodes={nodes}
          label="Find a node on the map"
          placeholder="Find a node"
          onPick={onPick}
          inputRef={searchRef}
          shortcut="/"
          className="min-w-0 flex-1 sm:w-40 sm:flex-none xl:w-56"
        />
        <Popover>
          <PopoverTrigger className={iconButton} aria-label="Display settings">
            <SlidersHorizontal aria-hidden="true" />
          </PopoverTrigger>
          <PopoverContent
            align="end"
            className="dark w-72 border-white/10 bg-[#0b1224]/95 backdrop-blur-md"
          >
            <DisplaySettings preferences={preferences} />
          </PopoverContent>
        </Popover>
        <Popover>
          <PopoverTrigger
            className={cn(iconButton, "hidden sm:inline-flex")}
            aria-label="Keyboard shortcuts"
          >
            <Keyboard aria-hidden="true" />
          </PopoverTrigger>
          <PopoverContent
            align="end"
            className="dark w-72 border-white/10 bg-[#0b1224]/95 backdrop-blur-md"
          >
            <p className="m-0 mb-2 text-[0.8125rem] font-semibold text-fg">Keyboard</p>
            <p className="m-0 mb-3 text-xs text-fg-muted">
              With the map focused (Tab to it), or anywhere for the search.
            </p>
            <dl className="m-0 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1.5 text-[0.8125rem]">
              {KEYBOARD_SHORTCUTS.map(([keys, action]) => (
                <div key={keys} className="contents">
                  <dt>
                    <kbd className="rounded border border-white/15 bg-black/30 px-1.5 py-0.5 font-mono text-[0.6875rem] text-fg">
                      {keys}
                    </kbd>
                  </dt>
                  <dd className="m-0 text-fg-muted">{action}</dd>
                </div>
              ))}
            </dl>
          </PopoverContent>
        </Popover>
      </div>
    </div>
  );
}

const QUALITY_LABEL: Record<QualityPreference, string> = {
  auto: "Automatic (steps down when slow)",
  high: "High: glow and particles",
  balanced: "Balanced",
  low: "Low: no effects",
};

function DisplaySettings({ preferences }: { preferences: MapPreferences }) {
  return (
    <div className="grid gap-3 text-[0.8125rem]">
      <p className="m-0 font-semibold text-fg">Display</p>
      <label className="grid gap-1 text-xs text-fg-muted">
        Rendering quality
        <select
          value={preferences.quality}
          onChange={(event) =>
            preferences.set({ quality: event.target.value as QualityPreference })
          }
          className="h-8 rounded-md border border-white/10 bg-black/40 px-2 text-[0.8125rem] text-fg"
        >
          {(Object.keys(QUALITY_LABEL) as QualityPreference[]).map((quality) => (
            <option key={quality} value={quality}>
              {QUALITY_LABEL[quality]}
            </option>
          ))}
        </select>
      </label>
      <label className="flex items-start gap-2.5">
        <input
          type="checkbox"
          checked={preferences.reducedMotion}
          disabled={preferences.systemReducedMotion}
          onChange={(event) => preferences.set({ reducedMotion: event.target.checked })}
          className="mt-0.5 size-4 accent-[#7dd3fc]"
        />
        <span className="grid gap-0.5">
          <span className="text-fg">Reduce motion</span>
          <span className="text-xs text-fg-muted">
            {preferences.systemReducedMotion
              ? "On, because your system asks for less motion."
              : "No drifting, no flowing particles, no camera flights."}
          </span>
        </span>
      </label>
      <label className="flex items-start gap-2.5">
        <input
          type="checkbox"
          checked={preferences.highContrast}
          disabled={preferences.systemHighContrast}
          onChange={(event) => preferences.set({ highContrast: event.target.checked })}
          className="mt-0.5 size-4 accent-[#7dd3fc]"
        />
        <span className="grid gap-0.5">
          <span className="text-fg">High contrast</span>
          <span className="text-xs text-fg-muted">
            {preferences.systemHighContrast
              ? "On, because your system asks for more contrast."
              : "No glow, solid thicker lines, brighter labels."}
          </span>
        </span>
      </label>
    </div>
  );
}
