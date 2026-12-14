import {
  BoxGeometry,
  ConeGeometry,
  DodecahedronGeometry,
  IcosahedronGeometry,
  OctahedronGeometry,
  SphereGeometry,
  TetrahedronGeometry,
  TorusGeometry,
  type BufferGeometry,
} from "three";

import type { SceneShape } from "../styles";

/**
 * One unit-sized geometry per shape (radius about 1; the instance matrix scales it to the
 * node). Faceted solids keep their flat normals, which gives them a crystalline look and makes
 * the shapes easy to tell apart at a distance. Polygon counts are kept low: thousands of
 * instances are drawn at once.
 */
export function createShapeGeometry(shape: SceneShape): BufferGeometry {
  switch (shape) {
    case "sphere":
      return new SphereGeometry(1, 20, 14);
    case "octahedron":
      return new OctahedronGeometry(1.2, 0);
    case "box":
      return new BoxGeometry(1.45, 1.45, 1.45);
    case "tetrahedron":
      return new TetrahedronGeometry(1.35, 0);
    case "cone":
      return new ConeGeometry(0.95, 1.8, 12).rotateX(Math.PI);
    case "icosahedron":
      return new IcosahedronGeometry(1.1, 0);
    case "dodecahedron":
      return new DodecahedronGeometry(1.1, 0);
    case "orb":
      return new SphereGeometry(0.8, 12, 8);
    case "torus":
      return new TorusGeometry(0.82, 0.3, 8, 20);
    case "diamond":
      return new OctahedronGeometry(1, 0).scale(0.8, 1.5, 0.8);
  }
}
