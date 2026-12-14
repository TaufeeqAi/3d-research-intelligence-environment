import { cn } from "@research/ui";

/** The product's mark: three linked nodes, for papers joined by evidence. */
export function BrandMark({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 32 32"
      aria-hidden="true"
      className={cn("size-7 shrink-0", className)}
      fill="none"
    >
      <rect width="32" height="32" rx="8" fill="url(#ri-brand)" />
      <path
        d="M10 21.5 16 10l6 11.5"
        stroke="white"
        strokeOpacity="0.55"
        strokeWidth="1.6"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path d="M10 21.5h12" stroke="white" strokeOpacity="0.55" strokeWidth="1.6" />
      <circle cx="16" cy="10" r="3" fill="white" />
      <circle cx="10" cy="21.5" r="2.6" fill="white" fillOpacity="0.9" />
      <circle cx="22" cy="21.5" r="2.6" fill="white" fillOpacity="0.9" />
      <defs>
        <linearGradient id="ri-brand" x1="0" y1="0" x2="32" y2="32" gradientUnits="userSpaceOnUse">
          <stop stopColor="#6366F1" />
          <stop offset="1" stopColor="#4338CA" />
        </linearGradient>
      </defs>
    </svg>
  );
}
