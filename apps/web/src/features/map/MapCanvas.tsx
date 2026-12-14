import { ResearchScene, type ResearchSceneProps, type SceneHandle } from "@research/scene";
import type { Ref } from "react";

/**
 * The 3D engine, behind a module boundary of its own: the page loads it with React.lazy, so
 * three.js and its renderer arrive only when a map is drawn, after the panels have rendered.
 * The handle is passed under its own name because a lazy component does not forward `ref`.
 */
export default function MapCanvas({
  sceneRef,
  ...props
}: ResearchSceneProps & { sceneRef: Ref<SceneHandle> }) {
  return <ResearchScene ref={sceneRef} {...props} />;
}
