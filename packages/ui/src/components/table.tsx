import { ArrowDown, ArrowUp, ChevronsUpDown } from "lucide-react";
import { useMemo, useState, type ComponentProps, type ReactNode } from "react";

import { cn } from "../lib/cn";

/* Primitives -------------------------------------------------------------------------------- */

export interface TableProps extends ComponentProps<"table"> {
  /** Classes for the scrolling frame around the table. */
  frameClassName?: string;
}

/** A table in a horizontally scrolling frame, so wide tables never widen the page. */
export function Table({ className, frameClassName, ...props }: TableProps) {
  return (
    <div className={cn("w-full overflow-x-auto", frameClassName)}>
      <table
        className={cn("w-full border-collapse text-left text-sm text-fg", className)}
        {...props}
      />
    </div>
  );
}

export function TableHeader({ className, ...props }: ComponentProps<"thead">) {
  return <thead className={cn("bg-surface-2/60", className)} {...props} />;
}

export function TableBody({ className, ...props }: ComponentProps<"tbody">) {
  return <tbody className={cn("[&>tr:last-child]:border-b-0", className)} {...props} />;
}

export function TableRow({ className, ...props }: ComponentProps<"tr">) {
  return (
    <tr
      className={cn(
        "border-b border-border transition-colors hover:bg-surface-2/50 data-[selected=true]:bg-accent-soft/60",
        className,
      )}
      {...props}
    />
  );
}

export function TableHead({ className, ...props }: ComponentProps<"th">) {
  return (
    <th
      className={cn(
        "h-9 border-b border-border px-3 text-left align-middle text-xs font-medium whitespace-nowrap text-fg-muted",
        "first:pl-5 last:pr-5",
        className,
      )}
      {...props}
    />
  );
}

export function TableCell({ className, ...props }: ComponentProps<"td">) {
  return (
    <td className={cn("px-3 py-2.5 align-middle first:pl-5 last:pr-5", className)} {...props} />
  );
}

/* Data table -------------------------------------------------------------------------------- */

export interface Column<T> {
  id: string;
  header: ReactNode;
  cell: (row: T) => ReactNode;
  /** The value sorted by; a column without one cannot be sorted. */
  sortValue?: (row: T) => string | number | boolean | null | undefined;
  align?: "left" | "right" | "center";
  className?: string;
  headerClassName?: string;
  /** Marks the cell as the row's header (th scope="row") for screen readers. */
  rowHeader?: boolean;
}

export interface DataTableProps<T> {
  columns: readonly Column<T>[];
  rows: readonly T[];
  rowKey: (row: T) => string;
  /** The table's accessible name, read before its rows. */
  caption: string;
  /** Shows the caption visually as well. */
  showCaption?: boolean;
  initialSort?: { column: string; descending?: boolean };
  /** Shown in place of the body when there are no rows. */
  empty?: ReactNode;
  rowProps?: (row: T) => ComponentProps<"tr"> & Record<`data-${string}`, string | undefined>;
  /** Shows at most this many rows, cut after sorting so a sort ranks every row. */
  limit?: number;
  className?: string;
  frameClassName?: string;
}

type SortState = { column: string; descending: boolean } | null;

const ALIGN = { left: "text-left", right: "text-right", center: "text-center" } as const;

function compare(a: unknown, b: unknown): number {
  const missingA = a === null || a === undefined || a === "";
  const missingB = b === null || b === undefined || b === "";
  if (missingA || missingB) return missingA === missingB ? 0 : missingA ? 1 : -1;
  if (typeof a === "number" && typeof b === "number") return a - b;
  if (typeof a === "boolean" && typeof b === "boolean") return Number(a) - Number(b);
  return String(a).localeCompare(String(b), undefined, { numeric: true, sensitivity: "base" });
}

/**
 * A table of records with sortable columns. Sorting happens on the rows given; paging and
 * filtering against the API stay with the page, which knows what the API can do.
 */
export function DataTable<T>({
  columns,
  rows,
  rowKey,
  caption,
  showCaption = false,
  initialSort,
  empty,
  rowProps,
  limit,
  className,
  frameClassName,
}: DataTableProps<T>) {
  const [sort, setSort] = useState<SortState>(
    initialSort
      ? { column: initialSort.column, descending: initialSort.descending ?? false }
      : null,
  );

  const sorted = useMemo(() => {
    const column = sort ? columns.find((candidate) => candidate.id === sort.column) : undefined;
    const value = column?.sortValue;
    if (!sort || !value) return limit === undefined ? rows : rows.slice(0, limit);
    const ordered = [...rows].sort((a, b) => {
      const result = compare(value(a), value(b));
      // Missing values stay last whichever way the column is sorted.
      const aMissing = value(a) === null || value(a) === undefined || value(a) === "";
      const bMissing = value(b) === null || value(b) === undefined || value(b) === "";
      if (aMissing || bMissing) return result;
      return sort.descending ? -result : result;
    });
    return limit === undefined ? ordered : ordered.slice(0, limit);
  }, [columns, rows, sort, limit]);

  function toggle(column: Column<T>) {
    setSort((current) => {
      if (!current || current.column !== column.id) return { column: column.id, descending: false };
      if (!current.descending) return { column: column.id, descending: true };
      return null;
    });
  }

  return (
    <Table className={className} frameClassName={frameClassName}>
      <caption
        className={cn(
          showCaption ? "caption-top px-5 pb-2 text-left text-xs text-fg-muted" : "sr-only",
        )}
      >
        {caption}
      </caption>
      <TableHeader>
        <tr>
          {columns.map((column) => {
            const active = sort?.column === column.id;
            const direction = active ? (sort?.descending ? "descending" : "ascending") : undefined;
            const align = ALIGN[column.align ?? "left"];
            return (
              <TableHead
                key={column.id}
                scope="col"
                aria-sort={column.sortValue ? (direction ?? "none") : undefined}
                className={cn(align, column.headerClassName)}
              >
                {column.sortValue ? (
                  <button
                    type="button"
                    onClick={() => toggle(column)}
                    className={cn(
                      "-mx-1.5 inline-flex items-center gap-1 rounded px-1.5 py-0.5 font-medium hover:bg-surface-3 hover:text-fg",
                      active && "text-fg",
                      column.align === "right" && "flex-row-reverse",
                    )}
                  >
                    {column.header}
                    {direction === "ascending" ? (
                      <ArrowUp aria-hidden="true" className="size-3.5" />
                    ) : direction === "descending" ? (
                      <ArrowDown aria-hidden="true" className="size-3.5" />
                    ) : (
                      <ChevronsUpDown aria-hidden="true" className="size-3.5 opacity-50" />
                    )}
                  </button>
                ) : (
                  column.header
                )}
              </TableHead>
            );
          })}
        </tr>
      </TableHeader>
      <TableBody>
        {sorted.length === 0 && empty ? (
          <tr>
            <td colSpan={columns.length} className="p-4">
              {empty}
            </td>
          </tr>
        ) : (
          sorted.map((row) => (
            <TableRow key={rowKey(row)} {...rowProps?.(row)}>
              {columns.map((column) => {
                const Cell = column.rowHeader ? "th" : "td";
                return (
                  <Cell
                    key={column.id}
                    scope={column.rowHeader ? "row" : undefined}
                    className={cn(
                      "px-3 py-2.5 align-middle font-normal first:pl-5 last:pr-5",
                      ALIGN[column.align ?? "left"],
                      column.align === "right" && "tabular-nums",
                      column.className,
                    )}
                  >
                    {column.cell(row)}
                  </Cell>
                );
              })}
            </TableRow>
          ))
        )}
      </TableBody>
    </Table>
  );
}
