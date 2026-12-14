import type { SceneInsets } from "../types";

/** The part of the canvas the caller leaves clear, as offsets and fractions of its size. */
export interface ClearArea {
  /** Pixels to shift the projection centre by, so the scene centres in the clear area. */
  offsetX: number;
  offsetY: number;
  /** Width and height of the clear area as fractions of the canvas. */
  width: number;
  height: number;
}

/** The smallest share of the canvas a view is framed into, however wide the panels are. */
const MIN_CLEAR = 0.25;

/**
 * Where the view should centre and how much of the canvas it may fill, given the panels laid
 * over it. Insets larger than the canvas allows are scaled back so something always shows.
 */
export function clearArea(
  insets: SceneInsets | null | undefined,
  width: number,
  height: number,
): ClearArea {
  if (!insets || width <= 0 || height <= 0) return { offsetX: 0, offsetY: 0, width: 1, height: 1 };
  const left = Math.max(0, insets.left ?? 0);
  const right = Math.max(0, insets.right ?? 0);
  const top = Math.max(0, insets.top ?? 0);
  const bottom = Math.max(0, insets.bottom ?? 0);
  const clearWidth = Math.max(MIN_CLEAR, 1 - (left + right) / width);
  const clearHeight = Math.max(MIN_CLEAR, 1 - (top + bottom) / height);
  // Shares of the covered width on each side, applied to what is actually covered.
  const coveredX = (1 - clearWidth) * width;
  const coveredY = (1 - clearHeight) * height;
  const sideX = left + right > 0 ? (left - right) / (left + right) : 0;
  const sideY = top + bottom > 0 ? (top - bottom) / (top + bottom) : 0;
  return {
    // A view window moved left by d pixels shows the scene d pixels further right.
    offsetX: sideX === 0 ? 0 : -(sideX * coveredX) / 2,
    offsetY: sideY === 0 ? 0 : -(sideY * coveredY) / 2,
    width: clearWidth,
    height: clearHeight,
  };
}
