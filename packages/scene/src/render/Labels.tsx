import { Text } from "@react-three/drei";
import { useFrame } from "@react-three/fiber";
import { useEffect, useMemo, useRef } from "react";
import { MeshBasicMaterial, Vector3, type Group, type Material } from "three";

import type { SceneEngine } from "../engine/engine";
import type { LayoutGuide } from "../layout/common";
import { SCENE_SURFACE } from "../styles";
import { LabelDeclutter, labelLift, labelPixelSize } from "./declutter";
import { LABEL_FONT, configureLabels } from "./font";
import { labelText } from "./labelText";

/** World size of a label per unit of camera distance: keeps labels at a steady screen size. */
const SCREEN_SCALE = 0.0165;
/** The selected node's label is drawn this much larger than the rest. */
const PRIMARY_SCALE = 1.12;
/**
 * Paper titles are long; the inspector shows them whole. On the map a hub's label only has to
 * be recognisable, and a short one leaves room for more of them.
 */
const MAX_CHARACTERS = 34;
const MAX_PRIMARY_CHARACTERS = 60;

function truncateLabel(name: string, primary: boolean): string {
  const text = labelText(name);
  const limit = primary ? MAX_PRIMARY_CHARACTERS : MAX_CHARACTERS;
  return text.length > limit ? `${text.slice(0, limit - 1).trimEnd()}…` : text;
}

/** Labels draw over everything and are never tone mapped: they must stay crisp and legible. */
function useLabelMaterial(): Material {
  const material = useMemo(
    () =>
      new MeshBasicMaterial({
        transparent: true,
        depthTest: false,
        depthWrite: false,
        toneMapped: false,
      }),
    [],
  );
  useEffect(() => () => material.dispose(), [material]);
  return material;
}

export interface LabelItem {
  index: number;
  id: string;
  text: string;
  /** A second, quieter line: kind, year, links. Shown for the selected and hovered nodes. */
  detail: string | null;
  primary: boolean;
}

interface NodeLabelsProps {
  engine: SceneEngine;
  items: readonly LabelItem[];
  highContrast: boolean;
  /** Labels appear and disappear at once rather than fading. */
  reducedMotion: boolean;
}

/**
 * Labels for a chosen few nodes; text is set once, position and size follow every frame, and
 * labels that would overlap a more important one step aside.
 */
export function NodeLabels({ engine, items, highContrast, reducedMotion }: NodeLabelsProps) {
  configureLabels();
  const material = useLabelMaterial();
  const declutter = useMemo(() => new LabelDeclutter(), []);
  const placements = useMemo(
    () =>
      items.map((item) => ({
        id: item.id,
        index: item.index,
        characters: truncateLabel(item.text, item.primary).length,
        tall: item.detail !== null,
        forced: item.primary,
        scale: item.primary ? PRIMARY_SCALE : 1,
      })),
    [items],
  );

  // After the engine has moved the nodes (-2), before the labels read the result (0).
  useFrame(({ camera, size }) => {
    const pixels = labelPixelSize(camera, size.height, SCREEN_SCALE);
    declutter.update(camera, size, placements, engine, pixels);
  }, -1.5);

  return (
    <>
      {items.map((item) => (
        <NodeLabel
          key={item.id}
          engine={engine}
          item={item}
          material={material}
          declutter={declutter}
          highContrast={highContrast}
          reducedMotion={reducedMotion}
        />
      ))}
    </>
  );
}

interface NodeLabelProps {
  engine: SceneEngine;
  item: LabelItem;
  material: Material;
  declutter: LabelDeclutter;
  highContrast: boolean;
  reducedMotion: boolean;
}

const position = new Vector3();
const up = new Vector3();

function NodeLabel({
  engine,
  item,
  material,
  declutter,
  highContrast,
  reducedMotion,
}: NodeLabelProps) {
  const group = useRef<Group>(null);
  const label = useRef<{ fillOpacity: number; outlineOpacity: number } | null>(null);
  const detail = useRef<{ fillOpacity: number } | null>(null);
  const shown = useRef(0);

  useFrame(({ camera }, delta) => {
    const node = group.current;
    if (!node || !engine.nodePosition(item.index, position)) return;
    const distance = Math.max(1, camera.position.distanceTo(position));
    const scale = distance * SCREEN_SCALE * (item.primary ? PRIMARY_SCALE : 1);
    // Above the node as the camera sees it, so labels clear their node from any angle.
    up.setFromMatrixColumn(camera.matrixWorld, 1).normalize();
    node.position
      .copy(position)
      .addScaledVector(up, engine.nodeRadius(item.index) * labelLift(item.primary) + scale * 0.25);
    node.quaternion.copy(camera.quaternion);
    node.scale.setScalar(scale);
    // Fade towards what the declutter decided (about a tenth of a second), so labels do not
    // pop; under reduced motion they switch at once.
    const target = item.primary ? 1 : declutter.target(item.id);
    shown.current = reducedMotion
      ? target
      : shown.current + (target - shown.current) * Math.min(1, delta * 12);
    const opacity = Math.min(1, engine.nodeOpacity(item.index) * 1.15) * shown.current;
    node.visible = opacity > 0.01;
    if (label.current) {
      label.current.fillOpacity = opacity;
      label.current.outlineOpacity = opacity * 0.9;
    }
    if (detail.current) detail.current.fillOpacity = opacity * 0.9;
  });

  const outline = highContrast ? 0.16 : 0.1;
  return (
    <group ref={group} visible={false}>
      <Text
        ref={label}
        font={LABEL_FONT}
        material={material}
        fontSize={1}
        color={highContrast ? "#ffffff" : SCENE_SURFACE.text}
        anchorX="center"
        anchorY="bottom"
        outlineWidth={outline}
        outlineColor={SCENE_SURFACE.background}
        renderOrder={40}
        maxWidth={40}
        textAlign="center"
      >
        {truncateLabel(item.text, item.primary)}
      </Text>
      {item.detail ? (
        <Text
          ref={detail}
          font={LABEL_FONT}
          material={material}
          fontSize={0.7}
          color={highContrast ? "#dfe6f3" : SCENE_SURFACE.textMuted}
          anchorX="center"
          anchorY="top"
          position={[0, -0.15, 0]}
          outlineWidth={outline}
          outlineColor={SCENE_SURFACE.background}
          renderOrder={40}
        >
          {labelText(item.detail)}
        </Text>
      ) : null}
    </group>
  );
}

interface GuideLabelsProps {
  guides: readonly LayoutGuide[];
  highContrast: boolean;
}

/** Direction of a flat ring's label from its centre: 35 degrees round from +x toward +z. */
const RING_LABEL_COS = Math.cos((35 * Math.PI) / 180);
const RING_LABEL_SIN = Math.sin((35 * Math.PI) / 180);

/** Names of the guides (years, hop counts), small and muted. */
export function GuideLabels({ guides, highContrast }: GuideLabelsProps) {
  configureLabels();
  const material = useLabelMaterial();
  const items = useMemo(() => {
    const result: { key: string; text: string; at: [number, number, number] }[] = [];
    guides.forEach((guide, k) => {
      if (guide.type === "floor" || !guide.label) return;
      if (guide.type === "ring") {
        const [x, y, z] = guide.center;
        // A flat ring is labelled on its front-right side, nearer the default camera, where
        // the nodes on the ring are least likely to sit behind the text.
        const out = guide.radius + 2.5;
        const at: [number, number, number] =
          guide.axis === "x"
            ? [x, y + guide.radius + 1.2, z]
            : guide.axis === "y"
              ? [x + out * RING_LABEL_COS, y, z + out * RING_LABEL_SIN]
              : [x, y + guide.radius + 1.2, z];
        result.push({ key: `ring-${k}`, text: guide.label, at });
      } else {
        result.push({
          key: `axis-${k}`,
          text: guide.label,
          at: [guide.to[0], guide.to[1], guide.to[2] + 2],
        });
      }
    });
    return result;
  }, [guides]);

  return (
    <>
      {items.map((item) => (
        <GuideLabel
          key={item.key}
          text={item.text}
          at={item.at}
          material={material}
          highContrast={highContrast}
        />
      ))}
    </>
  );
}

interface GuideLabelProps {
  text: string;
  at: [number, number, number];
  material: Material;
  highContrast: boolean;
}

const guidePosition = new Vector3();

function GuideLabel({ text, at, material, highContrast }: GuideLabelProps) {
  const group = useRef<Group>(null);
  useFrame(({ camera }) => {
    const node = group.current;
    if (!node) return;
    guidePosition.set(at[0], at[1], at[2]);
    const distance = Math.max(1, camera.position.distanceTo(guidePosition));
    node.position.copy(guidePosition);
    node.quaternion.copy(camera.quaternion);
    node.scale.setScalar(distance * SCREEN_SCALE * 0.82);
  });
  return (
    <group ref={group}>
      <Text
        font={LABEL_FONT}
        material={material}
        fontSize={1}
        color={highContrast ? "#c9d3e6" : SCENE_SURFACE.textMuted}
        fillOpacity={highContrast ? 1 : 0.78}
        anchorX="center"
        anchorY="middle"
        letterSpacing={0.06}
        renderOrder={35}
      >
        {labelText(text)}
      </Text>
    </group>
  );
}
