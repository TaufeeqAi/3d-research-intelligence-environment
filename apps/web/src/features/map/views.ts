import type { MapView } from "./urlState";

/** The views of the map, in the order the switcher shows them. */
export const VIEW_OPTIONS: readonly { value: MapView; label: string; title: string }[] = [
  { value: "galaxy", label: "Galaxy", title: "Communities of the corpus as star systems" },
  { value: "relations", label: "Relations", title: "Rings of links around one node" },
  { value: "timeline", label: "Timeline", title: "The corpus along the years" },
  { value: "semantic", label: "Semantic", title: "Papers placed by the words of their text" },
  {
    value: "evidence",
    label: "Evidence",
    title: "One node, its links and the passages behind them",
  },
];
