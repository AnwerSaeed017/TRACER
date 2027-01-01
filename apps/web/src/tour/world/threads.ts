import {
  AdditiveBlending, BoxGeometry, BufferAttribute, BufferGeometry, Color, Group, InstancedMesh, Matrix4, Mesh,
  MeshStandardMaterial, Quaternion, ShaderMaterial, Vector3,
} from "three";
import { LATE, PLAN, WARM } from "./things";

/* Goods on their way from one place to another: an arc of light, and a box for every ten pieces. */

export type Tone = "late" | "plan" | "stock";
const TONES: Record<Tone, Color> = { late: LATE, plan: PLAN, stock: WARM };

const SEGMENTS = 64;
const SIDES = 6;
/** Every arc is the same strip; where it goes is decided in the shader, so it can follow a moving ship. */
const strip = (() => {
  const at = new Float32Array((SEGMENTS + 1) * SIDES * 2);
  const index: number[] = [];
  for (let s = 0; s <= SEGMENTS; s++)
    for (let a = 0; a < SIDES; a++) {
      at.set([s / SEGMENTS, (a / SIDES) * Math.PI * 2], (s * SIDES + a) * 2);
      if (s < SEGMENTS) {
        const [p, q] = [s * SIDES + a, s * SIDES + ((a + 1) % SIDES)];
        index.push(p, q, p + SIDES, q, q + SIDES, p + SIDES);
      }
    }
  const geometry = new BufferGeometry();
  geometry.setAttribute("position", new BufferAttribute(new Float32Array((at.length / 2) * 3), 3));
  geometry.setAttribute("at", new BufferAttribute(at, 2));
  geometry.setIndex(index);
  return geometry;
})();
const crate = new BoxGeometry(0.36, 0.36, 0.36);

export class Thread {
  readonly group = new Group();
  private readonly line: ShaderMaterial;
  private readonly boxes: InstancedMesh;
  private readonly cloth: MeshStandardMaterial;
  private shown = 0;
  private leaving = false;
  private travelled = 0;
  /** 0 to 1: how far the goods have really come, once the plan is carried out. */
  arrived: number | null = null;

  constructor(readonly key: string, readonly from: Vector3, readonly to: Vector3, count: number, tone: Tone) {
    this.line = new ShaderMaterial({
      uniforms: {
        a: { value: from }, b: { value: to }, high: { value: 0 }, drawn: { value: 0 }, seen: { value: 1 }, time: { value: 0 },
        colour: { value: TONES[tone] }, wide: { value: 0.045 + Math.min(count, 20) * 0.004 },
      },
      transparent: true,
      depthWrite: false,
      blending: AdditiveBlending,
      vertexShader: /* glsl */ `attribute vec2 at; uniform vec3 a, b; uniform float high, wide; varying float t;
        vec3 place(float t) { vec3 p = mix(a, b, t); p.y += high * 4. * t * (1. - t); return p; }
        void main() { t = at.x; vec3 p = place(t), f = normalize(place(t + .01) - place(t - .01));
          vec3 s = normalize(cross(f, vec3(0., 1., .001))), u = cross(s, f);
          p += (s * cos(at.y) + u * sin(at.y)) * wide; gl_Position = projectionMatrix * viewMatrix * vec4(p, 1.); }`,
      fragmentShader: /* glsl */ `uniform vec3 colour; uniform float drawn, seen, time; varying float t;
        void main() { if (t > drawn) discard; float pulse = .5 + .5 * sin(t * 42. - time * 5.);
          float head = smoothstep(.12, 0., drawn - t) * step(drawn, .999);
          gl_FragColor = vec4(colour * (.55 + pulse * .6 + head * 3.), seen * .85); }`,
    });
    const mesh = new Mesh(strip, this.line);
    mesh.frustumCulled = false;
    this.cloth = new MeshStandardMaterial({ color: TONES[tone], emissive: TONES[tone], emissiveIntensity: 0.55, roughness: 0.5 });
    this.boxes = new InstancedMesh(crate, this.cloth, Math.max(1, Math.round(count)));
    this.boxes.frustumCulled = false;
    this.group.add(mesh, this.boxes);
  }

  leave() {
    this.leaving = true;
  }

  /** False when nothing is left to see. */
  frame(dt: number, time: number): boolean {
    this.shown = this.leaving ? this.shown - dt * 2.4 : Math.min(1, this.shown + dt * 0.9);
    if (this.shown <= 0 && this.leaving) return false;
    const u = this.line.uniforms;
    const high = 1.6 + this.from.distanceTo(this.to) * 0.17;
    u.high!.value = high;
    u.time!.value = time;
    u.drawn!.value = this.leaving ? 1 : 1 - (1 - this.shown) ** 3;
    u.seen!.value = this.leaving ? Math.max(0, this.shown) : this.arrived === 1 ? 0.25 : 1;
    this.travelled += dt * 0.085;
    const n = this.boxes.count;
    for (let i = 0; i < n; i++) {
      // Running in a circle while it is a plan; one after the other, and staying, when it is done.
      const t = this.arrived === null ? (this.travelled + i / n) % 1 : Math.min(1, Math.max(0, this.arrived * 1.5 - (i / n) * 0.5));
      const size = this.shown * Math.min(1, t * 9, this.arrived === null ? (1 - t) * 9 : t >= 1 ? 0 : 1);
      PLACE.lerpVectors(this.from, this.to, t);
      PLACE.y += high * 4 * t * (1 - t);
      TURN.setFromAxisAngle(UP, time * 0.7 + i);
      this.boxes.setMatrixAt(i, M.compose(PLACE, TURN, SIZE.setScalar(Math.max(0.0001, size))));
    }
    this.boxes.instanceMatrix.needsUpdate = true;
    return true;
  }

  dispose() {
    this.line.dispose();
    this.cloth.dispose();
    this.boxes.dispose();
  }
}
const M = new Matrix4();
const PLACE = new Vector3();
const SIZE = new Vector3();
const TURN = new Quaternion();
const UP = new Vector3(0, 1, 0);
