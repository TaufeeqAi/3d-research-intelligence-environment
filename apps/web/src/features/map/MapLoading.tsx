/**
 * Shown while the map's data or its layout is on the way: concentric rings sweeping like a
 * scanner. The sweep stops for anyone who asks the system for less motion.
 */
export function MapLoading({ message, detail }: { message: string; detail?: string }) {
  return (
    <div
      role="status"
      aria-live="polite"
      className="absolute inset-0 z-20 grid place-items-center bg-[#060912]/70"
    >
      <div className="grid justify-items-center gap-5">
        <div aria-hidden="true" className="relative size-28">
          <span className="absolute inset-0 rounded-full border border-[#7dd3fc]/20" />
          <span className="absolute inset-4 rounded-full border border-[#7dd3fc]/25" />
          <span className="absolute inset-8 rounded-full border border-[#7dd3fc]/35" />
          <span className="absolute inset-[3.25rem] rounded-full bg-[#7dd3fc]/70 shadow-[0_0_18px_4px_rgba(125,211,252,0.45)]" />
          <span className="absolute inset-0 rounded-full bg-[conic-gradient(from_0deg,transparent_0deg,rgba(125,211,252,0.28)_50deg,transparent_60deg)] motion-safe:animate-[spin_2.4s_linear_infinite]" />
        </div>
        <div className="grid justify-items-center gap-1">
          <p className="m-0 font-mono text-[0.75rem] tracking-[0.2em] text-[#cfe9ff] uppercase">
            {message}
          </p>
          {detail ? <p className="m-0 text-[0.75rem] text-[#8fa3c4]">{detail}</p> : null}
        </div>
      </div>
    </div>
  );
}
