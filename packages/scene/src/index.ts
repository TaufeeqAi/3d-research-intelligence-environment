export { ResearchScene } from "./ResearchScene";
export type {
  ResearchSceneProps,
  SceneEdge,
  SceneGraph,
  SceneGroup,
  SceneHandle,
  SceneHighlight,
  SceneInsets,
  SceneLayoutMode,
  SceneLayoutState,
  SceneNode,
  SceneNodeKind,
  SceneQuality,
  SceneReviewState,
  SceneStats,
  Vec3,
} from "./types";

export {
  EDGE_FAMILIES,
  EDGE_TREATMENTS,
  KIND_ORDER,
  SCENE_HUES,
  SCENE_NEUTRALS,
  SCENE_STATUS,
  SCENE_SURFACE,
  edgeFamily,
  edgeFamilyStyle,
  edgeTreatment,
  kindStyle,
  reviewStyle,
  treatmentStyle,
  type EdgeFamily,
  type EdgeFamilyId,
  type EdgeTreatment,
  type KindStyle,
  type ReviewStyle,
  type SceneShape,
} from "./styles";

export {
  computeLayout,
  galaxyIterations,
  galaxyLayout,
  hopDistances,
  relationsLayout,
  seedLayout,
  semanticLayout,
  timelineLayout,
  timelineSector,
  toLayoutGraph,
  type LayoutGraph,
  type LayoutGuide,
  type LayoutOptions,
  type LayoutResult,
} from "./layout";

export { generateSyntheticGraph, type SyntheticGraphOptions } from "./synthetic";
