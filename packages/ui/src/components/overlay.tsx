import { X } from "lucide-react";
import { Dialog as D, DropdownMenu as M, Popover as P, Tooltip as T } from "radix-ui";
import type { ComponentProps, ReactNode } from "react";

import { cn } from "../lib/cn";

/* Dialog ------------------------------------------------------------------------------------ */

export const Dialog = D.Root;
export const DialogTrigger = D.Trigger;
export const DialogClose = D.Close;

const overlay = "fixed inset-0 z-50 bg-overlay backdrop-blur-[1px] animate-fade-in";

export interface DialogContentProps extends Omit<ComponentProps<typeof D.Content>, "title"> {
  title: ReactNode;
  description?: ReactNode;
  /** Buttons at the bottom; a Cancel button is up to the caller. */
  footer?: ReactNode;
  size?: "sm" | "md" | "lg" | "xl";
}

const SIZES = { sm: "max-w-sm", md: "max-w-lg", lg: "max-w-2xl", xl: "max-w-4xl" };

/** A modal dialog with a title (its accessible name), a close button and optional footer. */
export function DialogContent({
  title,
  description,
  footer,
  size = "md",
  className,
  children,
  ...props
}: DialogContentProps) {
  return (
    <D.Portal>
      <D.Overlay className={overlay} />
      <D.Content
        className={cn(
          "fixed top-[12vh] left-1/2 z-50 flex max-h-[76vh] w-[calc(100vw-2rem)] -translate-x-1/2 flex-col",
          "rounded-xl border border-border bg-surface shadow-pop outline-none animate-pop-in",
          SIZES[size],
          className,
        )}
        {...(description ? {} : { "aria-describedby": undefined })}
        {...props}
      >
        <div className="flex items-start justify-between gap-4 border-b border-border px-5 py-4">
          <div className="min-w-0">
            <D.Title className="m-0 text-base font-semibold text-fg">{title}</D.Title>
            {description ? (
              <D.Description className="m-0 mt-1 text-[0.8125rem] text-fg-muted">
                {description}
              </D.Description>
            ) : null}
          </div>
          <D.Close
            className="-mr-1 inline-flex size-8 items-center justify-center rounded-md text-fg-subtle hover:bg-surface-2 hover:text-fg"
            aria-label="Close"
          >
            <X className="size-4" />
          </D.Close>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">{children}</div>
        {footer ? (
          <div className="flex flex-wrap justify-end gap-2 border-t border-border px-5 py-3">
            {footer}
          </div>
        ) : null}
      </D.Content>
    </D.Portal>
  );
}

export interface SheetContentProps extends Omit<ComponentProps<typeof D.Content>, "title"> {
  title: ReactNode;
  description?: ReactNode;
  side?: "left" | "right";
  /** Hides the header visually; the title still names the sheet. */
  bare?: boolean;
}

/** A panel that slides in from the side, for details and for the sidebar on small screens. */
export function SheetContent({
  title,
  description,
  side = "right",
  bare = false,
  className,
  children,
  ...props
}: SheetContentProps) {
  return (
    <D.Portal>
      <D.Overlay className={overlay} />
      <D.Content
        className={cn(
          "fixed inset-y-0 z-50 flex w-[min(28rem,calc(100vw-3rem))] flex-col bg-surface shadow-pop outline-none",
          side === "right"
            ? "right-0 border-l border-border animate-slide-in-right"
            : "left-0 border-r border-border animate-slide-in-left",
          className,
        )}
        {...(description ? {} : { "aria-describedby": undefined })}
        {...props}
      >
        <div
          className={cn(
            "flex items-start justify-between gap-4 border-b border-border px-5 py-4",
            bare && "sr-only",
          )}
        >
          <div className="min-w-0">
            <D.Title className="m-0 text-base font-semibold text-fg">{title}</D.Title>
            {description ? (
              <D.Description className="m-0 mt-1 text-[0.8125rem] text-fg-muted">
                {description}
              </D.Description>
            ) : null}
          </div>
          <D.Close
            className="-mr-1 inline-flex size-8 items-center justify-center rounded-md text-fg-subtle hover:bg-surface-2 hover:text-fg"
            aria-label="Close"
          >
            <X className="size-4" />
          </D.Close>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto">{children}</div>
      </D.Content>
    </D.Portal>
  );
}

/* Dropdown menu ----------------------------------------------------------------------------- */

export const DropdownMenu = M.Root;
export const DropdownMenuTrigger = M.Trigger;
export const DropdownMenuGroup = M.Group;

export function DropdownMenuContent({
  className,
  sideOffset = 6,
  align = "start",
  ...props
}: ComponentProps<typeof M.Content>) {
  return (
    <M.Portal>
      <M.Content
        sideOffset={sideOffset}
        align={align}
        className={cn(
          "z-50 min-w-52 overflow-hidden rounded-lg border border-border bg-surface p-1 text-sm shadow-pop",
          "animate-pop-in",
          className,
        )}
        {...props}
      />
    </M.Portal>
  );
}

export function DropdownMenuItem({
  className,
  destructive = false,
  ...props
}: ComponentProps<typeof M.Item> & { destructive?: boolean }) {
  return (
    <M.Item
      className={cn(
        "relative flex cursor-default items-center gap-2 rounded-md px-2 py-1.5 outline-none select-none",
        "text-fg data-[highlighted]:bg-surface-2 data-[disabled]:pointer-events-none data-[disabled]:opacity-50",
        "[&_svg]:size-4 [&_svg]:shrink-0 [&_svg]:text-fg-subtle",
        destructive && "text-danger [&_svg]:text-danger data-[highlighted]:bg-danger-soft",
        className,
      )}
      {...props}
    />
  );
}

export function DropdownMenuLabel({ className, ...props }: ComponentProps<typeof M.Label>) {
  return (
    <M.Label
      className={cn("px-2 py-1.5 text-xs font-medium text-fg-subtle", className)}
      {...props}
    />
  );
}

export function DropdownMenuSeparator({ className, ...props }: ComponentProps<typeof M.Separator>) {
  return <M.Separator className={cn("-mx-1 my-1 h-px bg-border", className)} {...props} />;
}

/* Tooltip and popover ----------------------------------------------------------------------- */

export const TooltipProvider = T.Provider;

export interface TooltipProps {
  content: ReactNode;
  children: ReactNode;
  side?: "top" | "right" | "bottom" | "left";
}

/** A short label shown on hover and focus. Never the only place information lives. */
export function Tooltip({ content, children, side = "top" }: TooltipProps) {
  return (
    <T.Root delayDuration={250}>
      <T.Trigger asChild>{children}</T.Trigger>
      <T.Portal>
        <T.Content
          side={side}
          sideOffset={6}
          className="z-50 max-w-xs rounded-md bg-fg px-2 py-1 text-xs font-medium text-background shadow-pop animate-fade-in"
        >
          {content}
        </T.Content>
      </T.Portal>
    </T.Root>
  );
}

export const Popover = P.Root;
export const PopoverTrigger = P.Trigger;

export function PopoverContent({
  className,
  sideOffset = 6,
  align = "start",
  ...props
}: ComponentProps<typeof P.Content>) {
  return (
    <P.Portal>
      <P.Content
        sideOffset={sideOffset}
        align={align}
        className={cn(
          "z-50 w-80 rounded-lg border border-border bg-surface p-4 text-sm shadow-pop outline-none animate-pop-in",
          className,
        )}
        {...props}
      />
    </P.Portal>
  );
}
