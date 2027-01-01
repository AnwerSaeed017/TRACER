import { CatmullRomCurve3, Vector3 } from "three";

/* Where everything is. One unit is about ten metres near the harbour and much more at sea: a model,
   not a map. */

export type Spot = "ship" | "stock" | "far" | "delta" | "hospital" | "pumps" | "works";

const at = (x: number, y: number, z: number) => new Vector3(x, y, z);

/** The height is where threads begin and end: the roofs. */
export const SPOTS: Record<Exclude<Spot, "ship">, Vector3> = {
  stock: at(3.4, 2.6, 2.6),
  hospital: at(-3.6, 4.6, -3.2),
  pumps: at(-4.2, 2.8, 4.4),
  far: at(-22.5, 2.9, 11),
  works: at(-27.4, 3.4, 15.4),
  delta: at(-17, 4.2, -19),
};
export const LIGHTHOUSE = at(8.6, 7.6, -6.4);
export const OWN = at(31, 0, 33);

/** Islands: x, z, radius and a number that makes each coast its own. */
export const ISLANDS: [number, number, number, number][] = [
  [0, 0, 9.5, 0.4],
  [-25, 13.5, 6.8, 2.1],
  [-17, -19, 5.2, 4.4],
  [OWN.x, OWN.z, 7.4, 5.3],
];
export const coast = (radius: number, kind: number, angle: number) =>
  radius * (1 + 0.1 * Math.sin(3 * angle + kind) + 0.06 * Math.sin(5 * angle + 2.3 * kind) + 0.03 * Math.sin(9 * angle - kind));

/** The way to the harbour. A day is DAY of it, and the ship lies as many days before the quay as it is late. */
const WAY = new CatmullRomCurve3(
  [at(150, 0, -120), at(104, 0, -74), at(72, 0, -54), at(44, 0, -36), at(25, 0, -19), at(17, 0, -5), at(12.6, 0, 4.5)],
  false,
  "centripetal",
);
const LENGTH = WAY.getLength();
const DAY = 7.5;
export const onTheWay = (daysAway: number, target = new Vector3()) =>
  WAY.getPointAt(Math.min(1, Math.max(0, 1 - (Math.max(0, daysAway) * DAY) / LENGTH)), target);
export const heading = (daysAway: number) => {
  const t = WAY.getTangentAt(Math.min(1, Math.max(0, 1 - (Math.max(0, daysAway) * DAY) / LENGTH)));
  return Math.atan2(t.x, t.z);
};
