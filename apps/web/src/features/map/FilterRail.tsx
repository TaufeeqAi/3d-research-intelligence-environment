import type { Project } from "@research/api-client";
import {
  EDGE_TREATMENTS,
  SCENE_STATUS,
  edgeFamilyStyle,
  kindStyle,
  treatmentStyle,
  type EdgeFamilyId,
} from "@research/scene/styles";
import { cn } from "@research/ui";
import { ChevronRight, FilterX } from "lucide-react";
import type { ReactNode } from "react";

import { formatCount } from "../../lib/format";
import { REVIEW_FILTERS, toggleInSet, type Facets, type ReviewFilter } from "./filters";
import { HudLabel, Segmented } from "./hud";
import { KindGlyph, LineGlyph } from "./KindGlyph";
import {
  CLEARED_FILTERS,
  MAP_LIMITS,
  hasFilters,
  type MapGrain,
  type MapLimit,
  type MapState,
} from "./urlState";

const REVIEW_LABEL: Record<ReviewFilter, string> = {
  accepted: "Accepted",
  proposed: "Waiting for review",
  disputed: "Disputed",
  mixed: "Mixed",
};

function Section({
  title,
  children,
  open = true,
}: {
  title: string;
  children: ReactNode;
  open?: boolean;
}) {
  return (
    <details open={open} className="group border-t border-white/[0.07] first:border-t-0">
      <summary className="flex cursor-pointer list-none items-center gap-1.5 px-3.5 py-2.5 select-none [&::-webkit-details-marker]:hidden">
        <ChevronRight
          aria-hidden="true"
          className="size-3 text-[#8fa3c4] transition-transform group-open:rotate-90"
        />
        <HudLabel>{title}</HudLabel>
      </summary>
      <div className="grid gap-1 px-3.5 pb-3">{children}</div>
    </details>
  );
}

function CheckRow({
  checked,
  onChange,
  icon,
  label,
  count,
}: {
  checked: boolean;
  onChange: () => void;
  icon: ReactNode;
  label: string;
  count?: number;
}) {
  return (
    <label
      className={cn(
        "flex cursor-pointer items-center gap-2 rounded-md px-1.5 py-1 text-[0.8125rem] transition-colors hover:bg-white/[0.05]",
        checked ? "text-[#e8eef9]" : "text-[#7b8aa6]",
      )}
    >
      <input
        type="checkbox"
        checked={checked}
        onChange={onChange}
        className="size-3.5 shrink-0 cursor-pointer accent-[#7dd3fc]"
      />
      {icon}
      <span className="min-w-0 flex-1 truncate">{label}</span>
      {count !== undefined ? (
        <span className="font-mono text-[0.6875rem] text-[#8fa3c4] tabular-nums">
          {formatCount(count)}
        </span>
      ) : null}
    </label>
  );
}

const selectClass =
  "h-8 w-full rounded-lg border border-white/[0.1] bg-black/35 px-2 text-[0.8125rem] text-[#e8eef9] focus:border-[#7dd3fc]/60 focus:ring-2 focus:ring-[#7dd3fc]/25 focus:outline-none";

export interface FilterRailProps {
  state: MapState;
  facets: Facets;
  levels: number[];
  /** Communities per level, for the level selector. */
  levelSizes: Record<number, number>;
  communityIndexStale: boolean;
  projects: readonly Project[];
  labelText: string;
  onLabelText: (text: string) => void;
  onChange: (patch: Partial<MapState>) => void;
}

export function FilterRail({
  state,
  facets,
  levels,
  levelSizes,
  communityIndexStale,
  projects,
  labelText,
  onLabelText,
  onChange,
}: FilterRailProps) {
  const kinds = facets.kinds.map((item) => item.kind as string);
  const families = facets.families.filter((family) => family.id !== "structural");
  const familyIds = families.map((family) => family.id);
  const years = facets.years;
  const level = state.level ?? (levels.length ? levels[levels.length - 1]! : null);
  const degreeMax = Math.max(1, Math.min(facets.maxDegree, 40));

  return (
    <div className="grid">
      {state.view === "evidence" ? (
        <p className="m-0 border-b border-white/[0.07] px-3.5 py-2.5 text-[0.75rem] leading-relaxed text-[#9aa6bd]">
          The evidence canvas shows every link of its node; these filters apply to the other views.
        </p>
      ) : null}
      <Section title="Scope">
        <Segmented<MapGrain>
          label="Detail"
          value={state.grain}
          onChange={(grain) => onChange({ grain })}
          options={[
            {
              value: "research",
              label: "Papers & entities",
              title: "Records folded into their paper",
            },
            {
              value: "records",
              label: "All records",
              title: "Versions, experiments and results too",
            },
          ]}
          className="w-full [&>button]:flex-1"
        />
        <label className="mt-1.5 grid gap-1 text-[0.75rem] text-[#9aa6bd]">
          Papers
          <select
            className={selectClass}
            value={state.project ?? ""}
            onChange={(event) => onChange({ project: event.target.value || null })}
          >
            <option value="">The whole workspace</option>
            {projects.map((project) => (
              <option key={project.id} value={project.id}>
                Project: {project.name}
              </option>
            ))}
          </select>
        </label>
        <label className="mt-1 grid gap-1 text-[0.75rem] text-[#9aa6bd]">
          Most connected nodes loaded
          <select
            className={selectClass}
            value={state.limit}
            onChange={(event) => onChange({ limit: Number(event.target.value) as MapLimit })}
          >
            {MAP_LIMITS.map((limit) => (
              <option key={limit} value={limit}>
                Up to {formatCount(limit)}
              </option>
            ))}
          </select>
        </label>
      </Section>

      {state.view === "galaxy" ? (
        <Section title="Communities">
          {levels.length === 0 ? (
            <p className="m-0 text-[0.75rem] leading-relaxed text-[#9aa6bd]">
              No theme index yet: the galaxy is shaped by links alone. Build one from Themes.
            </p>
          ) : (
            <>
              <label className="grid gap-1 text-[0.75rem] text-[#9aa6bd]">
                Group by
                <select
                  className={selectClass}
                  value={level ?? ""}
                  onChange={(event) => onChange({ level: Number(event.target.value) })}
                >
                  {levels.map((value, index) => (
                    <option key={value} value={value}>
                      {index === 0
                        ? "Broad themes"
                        : index === levels.length - 1
                          ? "Fine themes"
                          : `Level ${value}`}{" "}
                      ({levelSizes[value] ?? 0})
                    </option>
                  ))}
                </select>
              </label>
              {communityIndexStale ? (
                <p className="m-0 text-[0.75rem] leading-relaxed text-[#f5c26b]">
                  The themes were found in an older build of the graph; newer papers may sit outside
                  them.
                </p>
              ) : null}
            </>
          )}
        </Section>
      ) : null}

      <Section title="Nodes">
        {facets.kinds.map(({ kind, count }) => (
          <CheckRow
            key={kind}
            checked={!state.kinds || state.kinds.includes(kind)}
            onChange={() => {
              const next = toggleInSet(
                state.kinds ? new Set(state.kinds) : null,
                kind as string,
                kinds,
              );
              onChange({ kinds: next ? [...next] : null });
            }}
            icon={<KindGlyph kind={kind} />}
            label={kindStyle(kind).label}
            count={count}
          />
        ))}
        <label className="mt-1.5 grid gap-1 text-[0.75rem] text-[#9aa6bd]">
          Names containing
          <input
            value={labelText}
            onChange={(event) => onLabelText(event.target.value)}
            placeholder="e.g. diffusion"
            className={cn(selectClass, "placeholder:text-[#6b7a96]")}
          />
        </label>
      </Section>

      <Section title="Links">
        {families.map(({ id, count }) => {
          const family = edgeFamilyStyle(id);
          return (
            <CheckRow
              key={id}
              checked={!state.families || state.families.includes(id)}
              onChange={() => {
                const next = toggleInSet<EdgeFamilyId>(
                  state.families ? new Set(state.families) : null,
                  id,
                  familyIds,
                );
                onChange({ families: next ? [...next] : null });
              }}
              icon={<LineGlyph color={family.color} />}
              label={family.label}
              count={count}
            />
          );
        })}
        {facets.structural > 0 ? (
          <CheckRow
            checked={state.structural}
            onChange={() => onChange({ structural: !state.structural })}
            icon={<LineGlyph color={edgeFamilyStyle("structural").color} width={1.5} />}
            label="Mentions and results"
            count={facets.structural}
          />
        ) : null}
      </Section>

      <Section title="Review">
        {REVIEW_FILTERS.filter((review) => facets.review[review] > 0).map((review) => {
          const treatment = treatmentStyle(review);
          return (
            <CheckRow
              key={review}
              checked={!state.status || state.status.includes(review)}
              onChange={() => {
                const next = toggleInSet<ReviewFilter>(
                  state.status ? new Set(state.status) : null,
                  review,
                  REVIEW_FILTERS,
                );
                onChange({ status: next ? [...next] : null });
              }}
              icon={
                <LineGlyph
                  color={treatment.tint ?? "#c3cad8"}
                  dash={treatment.dash}
                  width={treatment.width + 0.4}
                />
              }
              label={REVIEW_LABEL[review]}
              count={facets.review[review]}
            />
          );
        })}
      </Section>

      {years ? (
        <Section title="Years">
          <YearRange
            min={years.min}
            max={years.max}
            from={state.from}
            to={state.to}
            onChange={(from, to) => onChange({ from, to })}
          />
        </Section>
      ) : null}

      <Section title="Connections" open={false}>
        <label className="grid gap-1 text-[0.75rem] text-[#9aa6bd]">
          <span className="flex justify-between">
            At least <span className="font-mono text-[#e8eef9]">{state.mindeg} links</span>
          </span>
          <input
            type="range"
            min={0}
            max={degreeMax}
            value={Math.min(state.mindeg, degreeMax)}
            onChange={(event) => onChange({ mindeg: Number(event.target.value) })}
            className="w-full accent-[#7dd3fc]"
          />
        </label>
      </Section>

      <Section title="How to read lines" open={false}>
        <ul className="m-0 grid list-none gap-1.5 p-0 text-[0.75rem] text-[#c3cad8]">
          {EDGE_TREATMENTS.filter((treatment) => treatment !== "rejected").map((treatment) => {
            const style = treatmentStyle(treatment);
            return (
              <li key={treatment} className="flex items-start gap-2">
                <LineGlyph
                  color={style.tint ?? "#c3cad8"}
                  dash={style.dash}
                  width={style.width + 0.4}
                  className="mt-1 h-2 w-6 shrink-0"
                />
                <span>{style.description}</span>
              </li>
            );
          })}
          <li className="flex items-start gap-2">
            <svg viewBox="0 0 24 8" aria-hidden="true" className="mt-0.5 h-2.5 w-6 shrink-0">
              <circle
                cx="12"
                cy="4"
                r="3"
                fill="none"
                stroke={SCENE_STATUS.flagged}
                strokeWidth="1.4"
              />
            </svg>
            <span>Red ring: a retracted paper.</span>
          </li>
          <li className="text-[#8fa3c4]">
            Position shows the layout of the view, never a finding: nearness is not similarity.
          </li>
        </ul>
      </Section>

      {hasFilters(state) || labelText ? (
        <div className="border-t border-white/[0.07] px-3.5 py-3">
          <button
            type="button"
            onClick={() => {
              onChange(CLEARED_FILTERS);
              onLabelText("");
            }}
            className="inline-flex h-7 items-center gap-1.5 rounded-md border border-white/[0.12] px-2.5 text-[0.75rem] font-medium text-[#e8eef9] hover:bg-white/[0.06]"
          >
            <FilterX aria-hidden="true" className="size-3.5" />
            Clear filters
          </button>
        </div>
      ) : null}
    </div>
  );
}

/** Two sliders for a range of years; the ends of the loaded graph mean "no limit". */
function YearRange({
  min,
  max,
  from,
  to,
  onChange,
}: {
  min: number;
  max: number;
  from: number | null;
  to: number | null;
  onChange: (from: number | null, to: number | null) => void;
}) {
  const low = Math.max(min, Math.min(from ?? min, max));
  const high = Math.min(max, Math.max(to ?? max, min));
  const set = (nextLow: number, nextHigh: number) =>
    onChange(nextLow <= min ? null : nextLow, nextHigh >= max ? null : nextHigh);
  if (min === max) {
    return <p className="m-0 text-[0.75rem] text-[#9aa6bd]">Every dated node is from {min}.</p>;
  }
  return (
    <div className="grid gap-1.5 text-[0.75rem] text-[#9aa6bd]">
      <p className="m-0 font-mono text-[0.8125rem] text-[#e8eef9] tabular-nums" aria-live="polite">
        {low} – {high}
      </p>
      <label className="grid gap-0.5">
        From
        <input
          type="range"
          min={min}
          max={max}
          value={low}
          onChange={(event) => {
            const value = Number(event.target.value);
            set(Math.min(value, high), high);
          }}
          className="w-full accent-[#7dd3fc]"
        />
      </label>
      <label className="grid gap-0.5">
        To
        <input
          type="range"
          min={min}
          max={max}
          value={high}
          onChange={(event) => {
            const value = Number(event.target.value);
            set(low, Math.max(value, low));
          }}
          className="w-full accent-[#7dd3fc]"
        />
      </label>
    </div>
  );
}
