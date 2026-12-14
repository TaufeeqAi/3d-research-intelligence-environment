import { Vector3, type Camera, type PerspectiveCamera } from "three";

import type { SceneEngine } from "../engine/engine";

export interface DeclutterItem {
  id: string;
  index: number;
  characters: number;
  /** Two lines (label and detail) rather than one. */
  tall: boolean;
  /** Always shown, and placed first: the selected node's label. */
  forced: boolean;
  /** Drawn larger than the others by this factor. */
  scale: number;
}

/** A rectangle on screen, in CSS pixels; y grows downwards. */
export interface ScreenBox {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

/** Approximate advance of one character of the label font, as a share of its size. */
const CHARACTER_WIDTH = 0.56;
/**
 * Clear space kept around each label, as shares of the label size. Generous vertically: two
 * titles a hair apart read as one block of text, so a label needs a visible gap to its
 * neighbour, not just no overlap.
 */
const PAD_X = 0.8;
const PAD_Y = 0.75;
/** Side of a cell of the placement grid, in CSS pixels. */
const CELL = 96;

/**
 * Greedy label placement. Boxes are taken in the order given (highest priority first); a box is
 * kept when it overlaps none already kept, and forced boxes are always kept. Null boxes (off
 * screen, behind the camera) are never kept. Kept boxes are bucketed in a uniform grid, so each
 * test only looks at its neighbours: O(n) for evenly spread labels, after the caller's sort.
 *
 * Returns 1 for each box kept and 0 for each one hidden.
 */
export function placeBoxes(
  boxes: readonly (ScreenBox | null)[],
  forced: readonly boolean[] = [],
  cell = CELL,
): Uint8Array {
  const kept = new Uint8Array(boxes.length);
  const grid = new Map<number, ScreenBox[]>();
  const key = (cx: number, cy: number) => (cx + 32768) * 65536 + (cy + 32768);
  const span = (box: ScreenBox) => [
    Math.floor(box.left / cell),
    Math.floor(box.top / cell),
    Math.floor(box.right / cell),
    Math.floor(box.bottom / cell),
  ];
  const overlaps = (box: ScreenBox) => {
    const [x0, y0, x1, y1] = span(box);
    for (let cx = x0!; cx <= x1!; cx += 1) {
      for (let cy = y0!; cy <= y1!; cy += 1) {
        for (const other of grid.get(key(cx, cy)) ?? []) {
          if (
            box.left < other.right &&
            box.right > other.left &&
            box.top < other.bottom &&
            box.bottom > other.top
          ) {
            return true;
          }
        }
      }
    }
    return false;
  };
  const insert = (box: ScreenBox) => {
    const [x0, y0, x1, y1] = span(box);
    for (let cx = x0!; cx <= x1!; cx += 1) {
      for (let cy = y0!; cy <= y1!; cy += 1) {
        const k = key(cx, cy);
        const list = grid.get(k);
        if (list) list.push(box);
        else grid.set(k, [box]);
      }
    }
  };
  // Forced boxes first, so nothing placed earlier can push them out of their own space.
  for (let k = 0; k < boxes.length; k += 1) {
    const box = boxes[k];
    if (box && forced[k]) {
      kept[k] = 1;
      insert(box);
    }
  }
  for (let k = 0; k < boxes.length; k += 1) {
    const box = boxes[k];
    if (!box || forced[k]) continue;
    if (!overlaps(box)) {
      kept[k] = 1;
      insert(box);
    }
  }
  return kept;
}

/**
 * The screen box of a label whose bottom centre sits at (x, y): text above, an optional detail
 * line below, with the clear space every label keeps around it.
 */
export function labelBox(
  x: number,
  y: number,
  characters: number,
  pixelSize: number,
  tall: boolean,
): ScreenBox {
  const width = characters * CHARACTER_WIDTH * pixelSize;
  const padX = PAD_X * pixelSize;
  const padY = PAD_Y * pixelSize;
  return {
    left: x - width / 2 - padX,
    right: x + width / 2 + padX,
    top: y - pixelSize * 1.2 - padY,
    bottom: y + (tall ? pixelSize * 0.95 : 0) + padY,
  };
}

/**
 * Height of a label's baseline above its node's centre, in node radii. The selected node's
 * label clears its halo (about 2.4 radii); the others sit just above their node.
 */
export function labelLift(primary: boolean): number {
  return primary ? 2.5 : 1.25;
}

const anchor = new Vector3();
const up = new Vector3();

/**
 * Decides which labels may show this frame: in priority order (selection first, then the path,
 * then lit neighbours and hubs), a label is shown only if its screen box, with clear space
 * around it, does not overlap one already placed. Labels of nodes behind the camera or off
 * screen are hidden. Results are read by the labels, which fade towards them.
 */
export class LabelDeclutter {
  private readonly shown = new Map<string, number>();
  private readonly boxes: (ScreenBox | null)[] = [];
  private readonly forced: boolean[] = [];

  /** 1 if the label may show, 0 if it must hide. */
  target(id: string): number {
    return this.shown.get(id) ?? 1;
  }

  update(
    camera: Camera,
    viewport: { width: number; height: number },
    items: readonly DeclutterItem[],
    engine: SceneEngine,
    /** Label size on screen, in CSS pixels. */
    pixelSize: number,
  ) {
    this.boxes.length = 0;
    this.forced.length = 0;
    up.setFromMatrixColumn(camera.matrixWorld, 1).normalize();
    for (const item of items) {
      this.forced.push(item.forced);
      if (!engine.nodePosition(item.index, anchor) || engine.nodeOpacity(item.index) < 0.02) {
        this.boxes.push(null);
        continue;
      }
      anchor.addScaledVector(up, engine.nodeRadius(item.index) * labelLift(item.forced));
      anchor.project(camera);
      if (anchor.z > 1 || Math.abs(anchor.x) > 1.05 || Math.abs(anchor.y) > 1.05) {
        this.boxes.push(null);
        continue;
      }
      const x = ((anchor.x + 1) / 2) * viewport.width;
      const y = ((1 - anchor.y) / 2) * viewport.height;
      this.boxes.push(labelBox(x, y, item.characters, pixelSize * item.scale, item.tall));
    }
    const kept = placeBoxes(this.boxes, this.forced);
    this.shown.clear();
    items.forEach((item, k) => this.shown.set(item.id, kept[k]!));
  }
}

/** Screen size, in CSS pixels, of a label scaled by `screenScale` x camera distance. */
export function labelPixelSize(camera: Camera, viewportHeight: number, screenScale: number) {
  const fov = (camera as PerspectiveCamera).fov ?? 50;
  return (screenScale * viewportHeight) / (2 * Math.tan((fov * Math.PI) / 360));
}
