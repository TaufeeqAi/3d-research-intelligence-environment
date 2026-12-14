import { CameraControls, CameraControlsImpl } from "@react-three/drei";
import { useFrame, useThree } from "@react-three/fiber";
import { useEffect, useMemo, useRef, type RefObject } from "react";
import { PerspectiveCamera, Vector3 } from "three";

import type { SceneEngine } from "../engine/engine";
import type { SceneInsets, SceneLayoutMode } from "../types";
import { neighbourhoodRadius } from "./framing";
import { clearArea, type ClearArea } from "./viewport";

const { ACTION } = CameraControlsImpl;

/** Seconds without input before the idle orbit starts. */
const IDLE_SECONDS = 6;
const IDLE_SPEED = 0.045;

export interface CameraCommands {
  flyTo(index: number): void;
  resetView(): void;
  zoom(step: number): void;
}

/** What to frame: a new value moves the camera to show a layout. */
export interface Framing {
  radius: number;
  /** Set for a long layout along the x axis: its radius across that axis. */
  breadth?: number | undefined;
  mode: SceneLayoutMode;
  dimensions: 2 | 3;
}

/** Where each view is first seen from (a direction from the centre towards the camera). */
function viewDirection(mode: SceneLayoutMode, dimensions: 2 | 3): Vector3 {
  // Not exactly vertical: a camera looking straight down has no defined "up".
  if (dimensions === 2) return new Vector3(0, 1, 0.0001).normalize();
  switch (mode) {
    case "timeline":
      // From the front left and a little above: the years run left to right and recede a
      // little, so the tunnel reads in depth.
      return new Vector3(-0.22, 0.3, 1).normalize();
    case "relations":
      // Well above the plane of the belts, so each shell reads as its own orbit.
      return new Vector3(0.3, 1.15, 1).normalize();
    case "semantic":
      return new Vector3(0.25, 0.45, 1).normalize();
    case "galaxy":
      return new Vector3(0.18, 0.42, 1).normalize();
  }
}

const FULL_VIEW: ClearArea = { offsetX: 0, offsetY: 0, width: 1, height: 1 };

/**
 * Distance at which the framing fills the view, or the part of it the caller's panels leave
 * clear. A sphere has to fit the narrower angle; a long layout runs across the screen, so its
 * length fits the width and its breadth the height.
 */
function fitDistance(camera: PerspectiveCamera, framing: Framing, area = FULL_VIEW): number {
  const half = Math.tan((camera.fov * Math.PI) / 180 / 2);
  const vertical = Math.atan(half * area.height);
  const horizontal = Math.atan(half * camera.aspect * area.width);
  const radius = Math.max(framing.radius, 4);
  const distance =
    framing.breadth === undefined
      ? radius / Math.sin(Math.min(vertical, horizontal))
      : Math.max(radius / Math.tan(horizontal), framing.breadth / Math.tan(vertical)) +
        framing.breadth;
  return distance * 1.04;
}

interface CameraRigProps {
  engine: SceneEngine;
  framing: Framing | null;
  dimensions: 2 | 3;
  reducedMotion: boolean;
  viewInsets: SceneInsets | null;
  commandsRef: RefObject<CameraCommands | null>;
}

/**
 * Orbit, pan and zoom with damping; fly-to for selections; a slow idle orbit that stops the
 * moment the user touches anything. In 2D the camera looks straight down and dragging pans.
 * Under reduced motion every move is instant and nothing turns by itself.
 */
export function CameraRig({
  engine,
  framing,
  dimensions,
  reducedMotion,
  viewInsets,
  commandsRef,
}: CameraRigProps) {
  const controlsRef = useRef<CameraControlsImpl | null>(null);
  const lastInput = useRef(0);
  const lastFraming = useRef<Framing | null>(null);

  // The clear area moves the projection centre (a view offset), so the layout sits in the
  // middle of what is visible without moving the camera or the canvas.
  const size = useThree((state) => state.size);
  const { top = 0, right = 0, bottom = 0, left = 0 } = viewInsets ?? {};
  const area = useMemo(
    () => clearArea({ top, right, bottom, left }, size.width, size.height),
    [top, right, bottom, left, size.width, size.height],
  );
  const areaRef = useRef(area);
  useEffect(() => {
    areaRef.current = area;
  }, [area]);
  const offset = useRef({ x: 0, y: 0 });

  // 2D locks the camera overhead and turns dragging into panning.
  useEffect(() => {
    const controls = controlsRef.current;
    if (!controls) return;
    const flat = dimensions === 2;
    controls.minPolarAngle = 0;
    controls.maxPolarAngle = flat ? 0 : Math.PI;
    controls.minAzimuthAngle = flat ? 0 : -Infinity;
    controls.maxAzimuthAngle = flat ? 0 : Infinity;
    controls.mouseButtons.left = flat ? ACTION.TRUCK : ACTION.ROTATE;
    controls.touches.one = flat ? ACTION.TOUCH_TRUCK : ACTION.TOUCH_ROTATE;
  }, [dimensions]);

  useEffect(() => {
    const controls = controlsRef.current;
    if (!controls) return;
    const mark = () => {
      lastInput.current = performance.now();
    };
    controls.addEventListener("controlstart", mark);
    return () => controls.removeEventListener("controlstart", mark);
  }, []);

  // Frame each new layout. Within the same view the camera keeps its angle and only moves in
  // or out; a new view starts from its own angle.
  useEffect(() => {
    const controls = controlsRef.current;
    if (!controls || !framing) return;
    const camera = controls.camera;
    if (!(camera instanceof PerspectiveCamera)) return;
    const previous = lastFraming.current;
    lastFraming.current = framing;
    const sameView =
      previous !== null &&
      previous.mode === framing.mode &&
      previous.dimensions === framing.dimensions;
    const direction = sameView
      ? controls.getPosition(new Vector3()).sub(controls.getTarget(new Vector3())).normalize()
      : viewDirection(framing.mode, framing.dimensions);
    const distance = fitDistance(camera, framing, areaRef.current);
    controls.maxDistance = distance * 5;
    lastInput.current = performance.now();
    void controls.setLookAt(
      direction.x * distance,
      direction.y * distance,
      direction.z * distance,
      0,
      0,
      0,
      !reducedMotion && previous !== null,
    );
  }, [framing, reducedMotion]);

  useEffect(() => {
    const target = new Vector3();
    const position = new Vector3();
    const commands: CameraCommands = {
      flyTo: (index) => {
        const controls = controlsRef.current;
        if (!controls || !engine.nodePosition(index, target)) return;
        const direction =
          dimensions === 2
            ? new Vector3(0, 1, 0.0001).normalize()
            : controls.getPosition(position).sub(controls.getTarget(new Vector3())).normalize();
        // The node and its neighbours fill the clear part of the view, never more than the
        // whole layout would.
        const framed = lastFraming.current;
        const radius = neighbourhoodRadius(
          engine.positions,
          index,
          engine.visibleNeighbours(index),
          engine.nodeRadius(index),
          framed?.radius,
        );
        const distance =
          controls.camera instanceof PerspectiveCamera
            ? fitDistance(
                controls.camera,
                { radius, mode: framed?.mode ?? "galaxy", dimensions },
                areaRef.current,
              )
            : Math.max(12, radius * 2.5);
        lastInput.current = performance.now();
        void controls.setLookAt(
          target.x + direction.x * distance,
          target.y + direction.y * distance,
          target.z + direction.z * distance,
          target.x,
          target.y,
          target.z,
          !reducedMotion,
        );
      },
      resetView: () => {
        const controls = controlsRef.current;
        const framed = lastFraming.current;
        if (!controls || !framed || !(controls.camera instanceof PerspectiveCamera)) return;
        const direction = viewDirection(framed.mode, framed.dimensions);
        const distance = fitDistance(controls.camera, framed, areaRef.current);
        lastInput.current = performance.now();
        void controls.setLookAt(
          direction.x * distance,
          direction.y * distance,
          direction.z * distance,
          0,
          0,
          0,
          !reducedMotion,
        );
      },
      zoom: (step) => {
        const controls = controlsRef.current;
        if (!controls) return;
        lastInput.current = performance.now();
        void controls.dolly(controls.distance * 0.3 * step, !reducedMotion);
      },
    };
    commandsRef.current = commands;
    return () => {
      if (commandsRef.current === commands) commandsRef.current = null;
    };
  }, [commandsRef, dimensions, engine, reducedMotion]);

  // Ease the view offset towards the clear area (at once under reduced motion), and keep it in
  // step with the canvas size, which a resize resets.
  useFrame((state, delta) => {
    const camera = state.camera;
    if (!(camera instanceof PerspectiveCamera)) return;
    const target = areaRef.current;
    const ease = reducedMotion ? 1 : 1 - Math.exp(-delta * 9);
    const current = offset.current;
    const x =
      Math.abs(target.offsetX - current.x) < 0.25
        ? target.offsetX
        : current.x + (target.offsetX - current.x) * ease;
    const y =
      Math.abs(target.offsetY - current.y) < 0.25
        ? target.offsetY
        : current.y + (target.offsetY - current.y) * ease;
    const { width, height } = state.size;
    const view = camera.view;
    const stale = view
      ? view.fullWidth !== width ||
        view.fullHeight !== height ||
        view.offsetX !== x ||
        view.offsetY !== y
      : x !== 0 || y !== 0;
    if (!stale) return;
    current.x = x;
    current.y = y;
    if (x === 0 && y === 0) camera.clearViewOffset();
    else camera.setViewOffset(width, height, x, y, width, height);
  });

  useFrame((_, delta) => {
    const controls = controlsRef.current;
    if (!controls || reducedMotion || dimensions === 2) return;
    if (performance.now() - lastInput.current < IDLE_SECONDS * 1000) return;
    if (engine.selectedIndex >= 0) return;
    void controls.rotate(delta * IDLE_SPEED, 0, false);
  });

  return (
    <CameraControls
      ref={controlsRef}
      makeDefault
      smoothTime={reducedMotion ? 0 : 0.45}
      draggingSmoothTime={reducedMotion ? 0 : 0.12}
      minDistance={1}
      dollyToCursor
    />
  );
}
