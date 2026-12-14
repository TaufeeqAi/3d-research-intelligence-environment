import type { SceneNodeKind } from "@research/scene";
import { kindStyle, type SceneShape } from "@research/scene/styles";
import type { ReactNode } from "react";

/**
 * The shape and colour a kind of node has on the map, drawn flat for legends and lists. The
 * shape matches the 3D geometry, so identity never rests on colour alone.
 */
const SHAPES: Record<SceneShape, (fill: string, stroke: string) => ReactNode> = {
  sphere: (fill, stroke) => <circle cx="8" cy="8" r="5.5" fill={fill} stroke={stroke} />,
  orb: (fill, stroke) => <circle cx="8" cy="8" r="3.75" fill={fill} stroke={stroke} />,
  octahedron: (fill, stroke) => (
    <path d="M8 1.75 14 8 8 14.25 2 8Z" fill={fill} stroke={stroke} strokeLinejoin="round" />
  ),
  diamond: (fill, stroke) => (
    <path d="M8 1.5 12 8 8 14.5 4 8Z" fill={fill} stroke={stroke} strokeLinejoin="round" />
  ),
  box: (fill, stroke) => (
    <rect x="2.75" y="2.75" width="10.5" height="10.5" rx="1.25" fill={fill} stroke={stroke} />
  ),
  tetrahedron: (fill, stroke) => (
    <path d="M8 2.25 14 13.25H2Z" fill={fill} stroke={stroke} strokeLinejoin="round" />
  ),
  cone: (fill, stroke) => (
    <>
      <path d="M8 2 13 12H3Z" fill={fill} stroke={stroke} strokeLinejoin="round" />
      <ellipse cx="8" cy="12" rx="5" ry="1.75" fill={fill} stroke={stroke} />
    </>
  ),
  icosahedron: (fill, stroke) => (
    <path
      d="M8 1.75 13.5 4.9V11.1L8 14.25 2.5 11.1V4.9Z"
      fill={fill}
      stroke={stroke}
      strokeLinejoin="round"
    />
  ),
  dodecahedron: (fill, stroke) => (
    <path
      d="M8 1.75 14.25 6.3 11.85 13.75H4.15L1.75 6.3Z"
      fill={fill}
      stroke={stroke}
      strokeLinejoin="round"
    />
  ),
  torus: (fill) => <circle cx="8" cy="8" r="4.5" fill="none" stroke={fill} strokeWidth="2.5" />,
};

export function KindGlyph({ kind, className }: { kind: SceneNodeKind; className?: string }) {
  const style = kindStyle(kind);
  const draw = SHAPES[style.shape] ?? SHAPES.orb;
  return (
    <svg
      viewBox="0 0 16 16"
      aria-hidden="true"
      className={className ?? "size-3.5 shrink-0"}
      style={{ overflow: "visible" }}
    >
      {draw(style.color, "rgba(255,255,255,0.35)")}
    </svg>
  );
}

/** A short line in an edge family's colour, dashed like the treatment it stands for. */
export function LineGlyph({
  color,
  dash,
  width = 2,
  className,
}: {
  color: string;
  dash?: readonly [number, number] | null;
  width?: number;
  className?: string;
}) {
  return (
    <svg viewBox="0 0 24 8" aria-hidden="true" className={className ?? "h-2 w-6 shrink-0"}>
      <line
        x1="1"
        y1="4"
        x2="23"
        y2="4"
        stroke={color}
        strokeWidth={width}
        strokeLinecap="round"
        strokeDasharray={dash ? `${dash[0] * 4} ${dash[1] * 4}` : undefined}
      />
    </svg>
  );
}
