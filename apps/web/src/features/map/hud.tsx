import { cn } from "@research/ui";
import type { ComponentProps, ReactNode } from "react";

/**
 * The map's heads-up display: glass panels floating over the dark canvas. The panels are
 * ordinary accessible HTML; the look (blur, hairlines, mono readouts, corner brackets) is
 * decoration and carries no information of its own.
 */

export function HudPanel({ className, children, ...props }: ComponentProps<"div">) {
  return (
    <div
      className={cn(
        "relative rounded-xl border border-white/[0.09] bg-[#0a1020]/78 text-fg shadow-[0_12px_40px_-12px_rgba(0,0,0,0.65)] backdrop-blur-md",
        // A faint inner top highlight reads as glass without lowering text contrast.
        "before:pointer-events-none before:absolute before:inset-x-3 before:top-0 before:h-px before:bg-gradient-to-r before:from-transparent before:via-[#7dd3fc]/35 before:to-transparent",
        className,
      )}
      {...props}
    >
      {children}
    </div>
  );
}

/** A small uppercase caption in the HUD's mono face. */
export function HudLabel({ className, children, ...props }: ComponentProps<"p">) {
  return (
    <p
      className={cn(
        "m-0 font-mono text-[0.625rem] font-medium tracking-[0.16em] text-[#8fa3c4] uppercase",
        className,
      )}
      {...props}
    >
      {children}
    </p>
  );
}

/** A label and a value in the readout style, e.g. "NODES 85/85". */
export function Readout({
  label,
  value,
  className,
}: {
  label: string;
  value: ReactNode;
  className?: string;
}) {
  return (
    <span
      className={cn(
        "inline-flex items-baseline gap-1.5 font-mono text-[0.6875rem] tracking-[0.12em] uppercase",
        className,
      )}
    >
      <span className="text-[#8fa3c4]">{label}</span>
      <span className="text-[#e8eef9] tabular-nums">{value}</span>
    </span>
  );
}

/** Thin brackets at the corners of the viewport, like a targeting frame. */
export function CornerBrackets() {
  const corner = "pointer-events-none absolute size-5 border-[#7dd3fc]/35";
  return (
    <div aria-hidden="true" className="pointer-events-none absolute inset-2 z-10">
      <span className={cn(corner, "top-0 left-0 rounded-tl-md border-t border-l")} />
      <span className={cn(corner, "top-0 right-0 rounded-tr-md border-t border-r")} />
      <span className={cn(corner, "bottom-0 left-0 rounded-bl-md border-b border-l")} />
      <span className={cn(corner, "right-0 bottom-0 rounded-br-md border-r border-b")} />
    </div>
  );
}

/** A pill-shaped toggle group used for the view and display switches. */
export function Segmented<T extends string>({
  label,
  options,
  value,
  onChange,
  className,
  labelClassName,
}: {
  label: string;
  options: readonly { value: T; label: string; icon?: ReactNode; title?: string }[];
  value: T;
  onChange: (value: T) => void;
  className?: string;
  /** Lets narrow screens hide the words and keep the icons (still read aloud). */
  labelClassName?: string;
}) {
  return (
    <div
      role="radiogroup"
      aria-label={label}
      className={cn(
        "inline-flex items-center gap-0.5 rounded-lg border border-white/[0.09] bg-black/30 p-0.5",
        className,
      )}
    >
      {options.map((option) => {
        const active = option.value === value;
        return (
          <button
            key={option.value}
            type="button"
            role="radio"
            aria-checked={active}
            title={option.title}
            onClick={() => onChange(option.value)}
            className={cn(
              "inline-flex h-7 items-center gap-1.5 rounded-md px-2 text-[0.75rem] font-medium whitespace-nowrap transition-colors outline-none focus-visible:ring-2 focus-visible:ring-[#7dd3fc]/70",
              "[&_svg]:size-3.5 [&_svg]:shrink-0",
              active
                ? "bg-[#7dd3fc]/14 text-[#e0f4ff] shadow-[inset_0_0_0_1px_rgba(125,211,252,0.35)]"
                : "text-[#9aa6bd] hover:bg-white/[0.06] hover:text-[#e8eef9]",
            )}
          >
            {option.icon}
            <span className={labelClassName}>{option.label}</span>
          </button>
        );
      })}
    </div>
  );
}
