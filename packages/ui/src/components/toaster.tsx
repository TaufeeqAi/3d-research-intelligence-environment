import { Toaster as Sonner } from "sonner";

/** Where confirmations appear. Mount once, near the root; call toast() from anywhere. */
export function Toaster({ theme }: { theme: "light" | "dark" }) {
  return (
    <Sonner
      theme={theme}
      position="bottom-right"
      closeButton
      toastOptions={{
        classNames: {
          toast:
            "rounded-lg! border! border-border! bg-surface! text-fg! shadow-pop! font-sans! text-sm!",
          description: "text-fg-muted!",
          actionButton: "bg-accent! text-accent-fg!",
        },
      }}
    />
  );
}
