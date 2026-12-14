import { ChevronDown } from "lucide-react";
import { createContext, useContext, useId, type ComponentProps, type ReactNode } from "react";

import { cn } from "../lib/cn";

interface FieldContextValue {
  id: string;
  describedBy?: string;
  invalid: boolean;
}

const FieldContext = createContext<FieldContextValue | null>(null);

/** The id, description and validity a control inside a Field takes unless it sets its own. */
function useFieldProps<P extends { id?: string; "aria-describedby"?: string }>(props: P) {
  const field = useContext(FieldContext);
  if (!field) return props;
  return {
    ...props,
    id: props.id ?? field.id,
    "aria-describedby": props["aria-describedby"] ?? field.describedBy,
    "aria-invalid": field.invalid || undefined,
  };
}

const control = [
  "w-full rounded-md border border-border-strong/80 bg-surface text-sm text-fg shadow-xs",
  "placeholder:text-fg-subtle transition-[border-color,box-shadow] outline-none",
  "hover:border-border-strong focus-visible:border-accent focus-visible:ring-3 focus-visible:ring-ring/40",
  "focus-visible:outline-none disabled:cursor-not-allowed disabled:opacity-60",
  "aria-invalid:border-danger aria-invalid:focus-visible:ring-danger/25",
];

export function Input({ className, ...props }: ComponentProps<"input">) {
  const fieldProps = useFieldProps(props);
  return <input data-slot="input" className={cn(control, "h-9 px-3", className)} {...fieldProps} />;
}

export function Textarea({ className, ...props }: ComponentProps<"textarea">) {
  const fieldProps = useFieldProps(props);
  return (
    <textarea
      data-slot="textarea"
      className={cn(control, "min-h-20 px-3 py-2 leading-relaxed", className)}
      {...fieldProps}
    />
  );
}

/** A native select, so keyboard, screen readers and form tests behave as everywhere else. */
export function Select({ className, children, ...props }: ComponentProps<"select">) {
  const fieldProps = useFieldProps(props);
  return (
    <span className={cn("relative inline-flex w-full", className)}>
      <select
        data-slot="select"
        className={cn(control, "h-9 appearance-none pr-8 pl-3")}
        {...fieldProps}
      >
        {children}
      </select>
      <ChevronDown
        aria-hidden="true"
        className="pointer-events-none absolute top-1/2 right-2.5 size-4 -translate-y-1/2 text-fg-subtle"
      />
    </span>
  );
}

export function Checkbox({ className, ...props }: Omit<ComponentProps<"input">, "type">) {
  const fieldProps = useFieldProps(props);
  return (
    <input
      type="checkbox"
      data-slot="checkbox"
      className={cn(
        "size-4 shrink-0 cursor-pointer rounded border-border-strong accent-[var(--accent)]",
        className,
      )}
      {...fieldProps}
    />
  );
}

export function Label({ className, ...props }: ComponentProps<"label">) {
  return (
    <label
      data-slot="label"
      className={cn("text-[0.8125rem] font-medium text-fg", className)}
      {...props}
    />
  );
}

export interface FieldProps {
  label: ReactNode;
  /** Help shown under the control and read with it. */
  hint?: ReactNode;
  /** A problem with the value; marks the control invalid and is read with it. */
  error?: ReactNode;
  children: ReactNode;
  className?: string;
  /** Shows the label beside the control instead of above it. */
  inline?: boolean;
  /** Hides the label visually; it is still the control's accessible name. */
  hideLabel?: boolean;
  id?: string;
}

/** A labelled form control with optional help and error text. */
export function Field({
  label,
  hint,
  error,
  children,
  className,
  inline = false,
  hideLabel = false,
  id,
}: FieldProps) {
  const generated = useId();
  const controlId = id ?? `field-${generated}`;
  const hintId = hint ? `${controlId}-hint` : undefined;
  const errorId = error ? `${controlId}-error` : undefined;
  const describedBy = [hintId, errorId].filter(Boolean).join(" ") || undefined;

  return (
    <FieldContext.Provider value={{ id: controlId, describedBy, invalid: Boolean(error) }}>
      <div
        data-slot="field"
        className={cn(inline ? "flex items-center gap-2" : "grid gap-1.5", className)}
      >
        <Label htmlFor={controlId} className={cn(hideLabel && "sr-only", inline && "shrink-0")}>
          {label}
        </Label>
        {children}
        {hint ? (
          <p id={hintId} className="m-0 text-xs text-fg-subtle">
            {hint}
          </p>
        ) : null}
        {error ? (
          <p id={errorId} className="m-0 text-xs font-medium text-danger">
            {error}
          </p>
        ) : null}
      </div>
    </FieldContext.Provider>
  );
}
