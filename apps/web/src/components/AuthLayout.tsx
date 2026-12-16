import { BookOpenCheck, GitCompareArrows, Lightbulb } from "lucide-react";
import type { ReactNode } from "react";

import { BrandMark } from "./shell/BrandMark";

const HIGHLIGHTS = [
  {
    icon: BookOpenCheck,
    title: "Every answer cites its evidence",
    text: "Claims and numbers link back to the highlighted passage in the paper.",
  },
  {
    icon: GitCompareArrows,
    title: "Results compared under their conditions",
    text: "Conflicts are proposed by rules and decided by reviewers.",
  },
  {
    icon: Lightbulb,
    title: "Hypotheses that can be falsified",
    text: "Each states what was searched and what would prove it wrong.",
  },
];

/**
 * The two-column page used before anyone is signed in: the brand panel on the left, the task
 * (signing in, connecting to a server, a server problem) on the right.
 */
export function AuthLayout({ children, aside }: { children: ReactNode; aside?: ReactNode }) {
  return (
    <div className="grid min-h-screen lg:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)]">
      <aside className="relative hidden overflow-hidden bg-[#12142b] p-12 text-white lg:flex lg:flex-col">
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 opacity-90"
          style={{
            background:
              "radial-gradient(60rem 30rem at 10% -10%, rgb(99 102 241 / 0.45), transparent 60%), radial-gradient(40rem 30rem at 110% 110%, rgb(56 189 248 / 0.25), transparent 60%)",
          }}
        />
        <div className="relative flex items-center gap-2.5">
          <BrandMark className="size-8" />
          <span className="text-base font-semibold tracking-tight">Research Intelligence</span>
        </div>
        <div className="relative mt-auto max-w-md">
          <p className="m-0 text-3xl font-semibold tracking-tight text-white">
            Evidence-first research intelligence for your lab.
          </p>
          <ul className="mt-10 grid list-none gap-6 p-0">
            {HIGHLIGHTS.map(({ icon: Icon, title, text }) => (
              <li key={title} className="flex gap-3.5">
                <span className="inline-flex size-9 shrink-0 items-center justify-center rounded-lg bg-white/10 ring-1 ring-white/15">
                  <Icon aria-hidden="true" className="size-4.5" />
                </span>
                <span>
                  <span className="block font-medium text-white">{title}</span>
                  <span className="block text-[0.8125rem] text-white/65">{text}</span>
                </span>
              </li>
            ))}
          </ul>
        </div>
        <p className="relative m-0 mt-12 text-xs text-white/45">
          Rules propose, people decide: nothing is accepted without review.
        </p>
      </aside>

      <section className="flex flex-col px-6 py-10 sm:px-12">
        <div className="flex items-center justify-between gap-4">
          <div className="flex items-center gap-2 lg:invisible">
            <BrandMark className="size-7" />
            <span className="font-semibold tracking-tight">Research Intelligence</span>
          </div>
          {aside}
        </div>

        <div className="mx-auto my-auto w-full max-w-sm py-12">{children}</div>
      </section>
    </div>
  );
}
