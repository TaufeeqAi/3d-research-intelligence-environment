import { Command as C } from "cmdk";
import { Search } from "lucide-react";
import { Dialog as D } from "radix-ui";
import type { ComponentProps, ReactNode } from "react";

import { cn } from "../lib/cn";

export interface CommandDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** The dialog's accessible name. */
  label: string;
  children: ReactNode;
  /** Filtering is the page's when it searches the API itself. */
  shouldFilter?: boolean;
}

/** A searchable list of places and actions, opened with a keyboard shortcut. */
export function CommandDialog({
  open,
  onOpenChange,
  label,
  children,
  shouldFilter,
}: CommandDialogProps) {
  return (
    <D.Root open={open} onOpenChange={onOpenChange}>
      <D.Portal>
        <D.Overlay className="fixed inset-0 z-50 bg-overlay animate-fade-in" />
        <D.Content
          aria-describedby={undefined}
          className={cn(
            "fixed top-[14vh] left-1/2 z-50 w-[calc(100vw-2rem)] max-w-xl -translate-x-1/2 overflow-hidden",
            "rounded-xl border border-border bg-surface shadow-pop outline-none animate-pop-in",
          )}
        >
          <D.Title className="sr-only">{label}</D.Title>
          <C label={label} shouldFilter={shouldFilter} loop className="flex flex-col">
            {children}
          </C>
        </D.Content>
      </D.Portal>
    </D.Root>
  );
}

/** A searchable list shown in place, for example a picker inside a dialog. */
export function Command({ className, ...props }: ComponentProps<typeof C>) {
  return (
    <C
      loop
      className={cn(
        "flex flex-col overflow-hidden rounded-lg border border-border bg-surface",
        className,
      )}
      {...props}
    />
  );
}

export function CommandInput({ className, ...props }: ComponentProps<typeof C.Input>) {
  return (
    <div className="flex items-center gap-2 border-b border-border px-4">
      <Search aria-hidden="true" className="size-4 shrink-0 text-fg-subtle" />
      <C.Input
        className={cn(
          "h-12 w-full bg-transparent text-sm text-fg outline-none placeholder:text-fg-subtle",
          className,
        )}
        {...props}
      />
    </div>
  );
}

export function CommandList({ className, ...props }: ComponentProps<typeof C.List>) {
  return (
    <C.List
      className={cn("max-h-[min(60vh,26rem)] overflow-y-auto overscroll-contain p-1.5", className)}
      {...props}
    />
  );
}

export function CommandEmpty(props: ComponentProps<typeof C.Empty>) {
  return <C.Empty className="px-3 py-8 text-center text-sm text-fg-muted" {...props} />;
}

export function CommandGroup({ className, ...props }: ComponentProps<typeof C.Group>) {
  return (
    <C.Group
      className={cn(
        "[&_[cmdk-group-heading]]:px-2.5 [&_[cmdk-group-heading]]:pt-2 [&_[cmdk-group-heading]]:pb-1",
        "[&_[cmdk-group-heading]]:text-[0.6875rem] [&_[cmdk-group-heading]]:font-medium",
        "[&_[cmdk-group-heading]]:tracking-wide [&_[cmdk-group-heading]]:text-fg-subtle [&_[cmdk-group-heading]]:uppercase",
        className,
      )}
      {...props}
    />
  );
}

export function CommandItem({ className, ...props }: ComponentProps<typeof C.Item>) {
  return (
    <C.Item
      className={cn(
        "flex cursor-default items-center gap-2.5 rounded-md px-2.5 py-2 text-sm text-fg outline-none select-none",
        "data-[selected=true]:bg-surface-2 data-[disabled=true]:opacity-50",
        "[&_svg]:size-4 [&_svg]:shrink-0 [&_svg]:text-fg-subtle",
        className,
      )}
      {...props}
    />
  );
}

export function CommandSeparator(props: ComponentProps<typeof C.Separator>) {
  return <C.Separator className="-mx-1.5 my-1 h-px bg-border" {...props} />;
}

export function CommandLoading(props: ComponentProps<typeof C.Loading>) {
  return <C.Loading className="px-3 py-2 text-xs text-fg-subtle" {...props} />;
}
