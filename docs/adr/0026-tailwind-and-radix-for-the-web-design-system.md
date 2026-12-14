# ADR-026: Tailwind CSS and Radix primitives for the web design system

| Field | Value |
|---|---|
| ID | ADR-026 |
| Title | Tailwind CSS and Radix primitives for the web design system |
| Status | Proposed |
| Date | 2026-12-14 |
| Deciders | Research experience (pending approval) |
| Milestone | M8 Web research workspace (revision) |

## Context

The first web workspace (M8) proved every journey without the 3D view, but it was styled by about 1,100 lines of hand-written CSS with no component library: no sidebar, no dashboard, no data tables with sorting, no dialogs, menus, command palette, icons or dark mode. Researchers judged it too plain for daily work, and every new screen re-invented its spacing, tables and states. The same React code also runs in the Tauri desktop shell (ADR-019), and the 3D scene (M9) will sit inside these pages, so the visual layer must be owned by the project, themeable, accessible and free of a vendor look.

## Problem

What should the shared visual layer of the research workspace be built on, so that screens are consistent, accessible, themeable in light and dark, and quick to build?

## Decision

- **Tailwind CSS v4** for styling, through `@tailwindcss/vite`. Design tokens are CSS variables with semantic names (`surface`, `fg-muted`, `accent`, `success`, `warning`, `danger`, …) in `packages/ui/src/theme.css`, mapped into Tailwind's theme, so a light and a dark theme swap values without touching a component.
- **Radix primitives** (the `radix-ui` package) for behaviour that is hard to make accessible: dialogs, side sheets, dropdown menus, tooltips and popovers. **cmdk** for the command palette and **sonner** for toasts. Icons come from **lucide-react**.
- **The components are ours.** `packages/ui` holds the components (Button, Badge, Card, Panel, Notice, EmptyState, Field and the form controls, DataTable and table primitives, dialogs, menus, StatCard, Progress, Skeleton, the command palette parts), written in the project in the shadcn style: Radix for behaviour, Tailwind classes for looks, `class-variance-authority` for variants. There is no third-party component theme to override.
- **Native form controls stay native.** Select, checkbox and file input are the browser's own elements, styled, so keyboards, screen readers and form tests behave as everywhere else.
- **The theme is the user's choice.** Light, dark or the system setting, remembered in `localStorage` (`ri.theme`) and applied to `<html>` before the first paint by a small same-origin script (allowed by the desktop shell's `script-src 'self'`).
- **No page-level stylesheet.** Screens are styled with utilities and the shared components. The app's own stylesheet keeps only element defaults and the rules that third-party markup needs (the pdf.js page and text layer), in CSS layers below Tailwind's utilities so a utility always wins.

## Alternatives considered

| Option | Why not chosen |
|---|---|
| Keep hand-written CSS | Every screen re-invents tables, states and spacing; no dialogs, menus or dark mode without writing them; the gap to a professional tool keeps growing. |
| Mantine | Complete and quick, but its own look and theming model; harder to blend with the 3D scene and to give the product its own identity. |
| Ant Design | A dense administration look out of the box; heavy, opinionated styling that is hard to change; its components own their markup, which fights our accessibility tests. |
| MUI (Material) | Material's visual language is recognisably Google's; runtime styling cost; theming through its own system rather than CSS variables. |

## Consequences

Positive:

- One visual language across the web app and the desktop shell, with light and dark themes from the same tokens.
- Accessible overlays (focus trapping, escape, labelling) come from Radix rather than hand-written code.
- Components can change freely: they live in the repository and are covered by its tests.

Negative:

- Long class lists in markup; mitigated by the shared components and `cn()` (clsx with tailwind-merge).
- The team maintains its own components instead of receiving fixes from a library.
- Tailwind v4 and Radix versions must be kept current; the pnpm release-age rule applies to them as to every dependency.

## Validation

The web tests (lint, types, component and journey tests) and the production build pass with the new layer; the journey tests query by role and accessible name, so they check that the redesign kept every screen usable without sight of it. The desktop build serves the same assets under its content security policy.

## Revisit trigger

A requirement the components cannot meet without rewriting much of them (for example a theming model per customer that CSS variables cannot express), or a Radix or Tailwind change that removes a capability the app depends on.

## Related

- [Web Research Workspace](../architecture/web-workspace.md) §2.1
- ADR-019 Remote-connected desktop first
- ADR-023 Uploaded PDFs are drawn in the client with pdf.js
