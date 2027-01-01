import {
  BackSide, Color, Mesh, PlaneGeometry, ShaderMaterial, SphereGeometry, Vector3, Vector4, type IUniform,
} from "three";
import { ISLANDS } from "./places";

/* The sea and the sky, which are one thing: the water shows the sky it lies under. */

/** Direction x and z, height, length, speed. The ship asks the same list how high it floats. */
const WAVES = [
  [0.86, 0.5, 0.62, 17, 1.5],
  [-0.35, 0.94, 0.36, 10.5, 1.25],
  [0.98, -0.2, 0.2, 6.1, 1.5],
  [0.4, 0.91, 0.1, 3.3, 1.7],
] as const;

/** Calm among the islands, rough outside. */
const roughness = (x: number, z: number) => {
  const t = Math.min(1, Math.max(0, (Math.hypot(x, z) - 14) / 50));
  return 0.14 + 0.86 * t * t * (3 - 2 * t);
};
export function waterAt(x: number, z: number, time: number, storm: number): number {
  let sum = 0;
  for (const [dx, dz, height, length, speed] of WAVES) {
    const k = (Math.PI * 2) / length;
    sum += height * (1.5 * Math.exp(Math.sin((dx * x + dz * z) * k + time * speed) - 1) - 0.7);
  }
  return sum * roughness(x, z) * storm;
}

export type Shared = Record<
  "alive" | "ring" | "ringColour" | "time" | "storm" | "sun" | "night" | "high" | "low" | "deep" | "lamps" | "glows" | "flash",
  IUniform
>;
export const LAMPS = 8;
export const shared = (): Shared => ({
  alive: { value: 0 }, // how far from the ship the chart has become a sea
  ring: { value: new Vector4(0, 0, -1, 0) },
  ringColour: { value: new Color() },
  time: { value: 0 },
  storm: { value: 1 },
  sun: { value: new Vector3(0.5, 0.12, -1).normalize() },
  night: { value: 1 },
  high: { value: new Color("#04121c") },
  low: { value: new Color("#1c5064") },
  deep: { value: new Color("#031019") },
  lamps: { value: Array.from({ length: LAMPS }, () => new Vector4(0, -99, 0, 0)) },
  glows: { value: Array.from({ length: LAMPS }, () => new Color(0)) },
  flash: { value: 0 },
});

const SKY = /* glsl */ `
  uniform vec3 sun, high, low, deep;
  uniform float night, flash, time;
  float hash(vec2 p) { p = fract(p * vec2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x * p.y); }
  float noise(vec2 p) {
    vec2 i = floor(p), f = fract(p); f = f * f * (3. - 2. * f);
    return mix(mix(hash(i), hash(i + vec2(1, 0)), f.x), mix(hash(i + vec2(0, 1)), hash(i + vec2(1, 1)), f.x), f.y);
  }
  // Noise and its slope at once: one look instead of three.
  vec2 slopes(vec2 p) {
    vec2 i = floor(p), f = fract(p), u = f * f * (3. - 2. * f), du = 6. * f * (1. - f);
    float a = hash(i), b = hash(i + vec2(1, 0)), c = hash(i + vec2(0, 1)), d = hash(i + vec2(1, 1));
    return du * (vec2(b - a, c - a) + (a - b - c + d) * u.yx);
  }
  float clouds(vec2 p) { return noise(p) * .5 + noise(p * 2.1 + 7.) * .27 + noise(p * 4.3 + 3.) * .15 + noise(p * 9.1) * .08; }
  vec3 air(vec3 d) { // the sky without its clouds
    float up = max(d.y, 0.), near = max(dot(d, sun), 0.);
    vec3 warm = mix(vec3(1., .52, .22), vec3(1., .86, .6), clamp(sun.y * 3., 0., 1.));
    return mix(low, high, pow(smoothstep(0., .62, up), .55)) + warm * (pow(near, 5.) * .34 + pow(near, 40.) * .5) * mix(.5, .45, night) * smoothstep(-.14, .06, sun.y);
  }
  vec3 sky(vec3 d) {
    float up = max(d.y, 0.);
    float near = max(dot(d, sun), 0.);
    vec3 warm = mix(vec3(1., .52, .22), vec3(1., .86, .6), clamp(sun.y * 3., 0., 1.));
    vec3 c = air(d);
    vec2 p = d.xz / (up + .16) * 1.35 + time * .006;
    float cover = smoothstep(.46, .82, clouds(p)) * smoothstep(.0, .2, up);
    c = mix(c, mix(high, low, .75) + warm * pow(near, 4.) * .5 * (1. - night) + flash * vec3(.5, .62, .8), cover * .72);
    return c;
  }`;

const fogged = /* glsl */ `
  vec3 hazed(vec3 c, vec3 from, vec3 at) {
    vec3 d = at - from; float far = length(d); d /= far; d.y = .015;
    return mix(c, air(normalize(d)), 1. - exp(-pow(far * .0062, 2.2)));
  }`;

export function makeSky(uniforms: Shared): Mesh {
  const mesh = new Mesh(
    new SphereGeometry(900, 48, 24),
    new ShaderMaterial({
      uniforms,
      side: BackSide,
      depthWrite: false,
      vertexShader: `varying vec3 dir; void main() { dir = position; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }`,
      fragmentShader: /* glsl */ `
        varying vec3 dir; ${SKY}
        void main() {
          vec3 d = normalize(dir);
          vec3 c = sky(d);
          // Stars, and the sun or the moon.
          vec2 cell = vec2(atan(d.z, d.x) * 90., asin(clamp(d.y, -1., 1.)) * 90.);
          float s = hash(floor(cell)); vec2 off = fract(cell) - .5;
          float veil = 1. - smoothstep(.42, .7, clouds(d.xz / (max(d.y, 0.) + .16) * 1.35 + time * .006));
          c += night * veil * smoothstep(.985, 1., s) * smoothstep(.32, 0., length(off)) * smoothstep(.03, .3, d.y) * vec3(.8, .9, 1.) * (.5 + .5 * sin(time * (1. + s * 2.) + s * 900.));
          c += smoothstep(.9993, .9997, dot(d, sun)) * vec3(2.4, 1.9, 1.3) * (1. - night);
          gl_FragColor = vec4(c, 1.);
        }`,
    }),
  );
  mesh.frustumCulled = false;
  return mesh;
}

export function makeSea(uniforms: Shared, fine: boolean): Mesh {
  const size = 560;
  const steps = fine ? 260 : 180;
  const geometry = new PlaneGeometry(size, size, steps, steps).rotateX(-Math.PI / 2);
  // Small triangles in the middle, large ones far away.
  const p = geometry.attributes.position!;
  for (let i = 0; i < p.count; i++) {
    const [x, z] = [p.getX(i) / (size / 2), p.getZ(i) / (size / 2)];
    p.setX(i, Math.sign(x) * Math.abs(x) ** 1.7 * size);
    p.setZ(i, Math.sign(z) * Math.abs(z) ** 1.7 * size);
  }
  const waves = WAVES.map((w) => `h += wave(p, vec2(${w[0].toFixed(3)}, ${w[1].toFixed(3)}), ${w[2].toFixed(3)}, ${w[3].toFixed(3)}, ${w[4].toFixed(3)}, slope);`).join("\n");
  const mesh = new Mesh(
    geometry,
    new ShaderMaterial({
      uniforms: {
        ...uniforms,
        islands: { value: ISLANDS.map((i) => new Vector4(...i)) },
        risen: { value: 0 },
        ship: { value: new Vector4() }, // where, its heading, and how fast
      },
      vertexShader: /* glsl */ `
        uniform float time, storm, alive; uniform vec4 ship; varying vec3 at; varying vec2 slant; varying float crest;
        float wave(vec2 p, vec2 d, float a, float len, float speed, inout vec2 slope) {
          float k = 6.2831853 / len, f = dot(d, p) * k + time * speed, e = 1.5 * exp(sin(f) - 1.);
          slope += d * (a * e * cos(f) * k); return a * (e - .7);
        }
        void main() {
          vec2 p = (modelMatrix * vec4(position, 1.)).xz; vec2 slope = vec2(0.); float h = 0.;
          ${waves}
          float rough = (.14 + .86 * smoothstep(14., 64., length(p))) * storm * smoothstep(alive + 2., alive - 16., length(p - ship.xy));
          at = vec3(p.x, h * rough, p.y); slant = slope * rough; crest = h * rough;
          gl_Position = projectionMatrix * viewMatrix * vec4(at, 1.);
        }`,
      fragmentShader: /* glsl */ `
        #define ISLANDS ${ISLANDS.length}
        uniform vec4 islands[ISLANDS], lamps[${LAMPS}], ship, ring; uniform vec3 ringColour; uniform float alive; uniform vec3 glows[${LAMPS}]; uniform float storm, risen;
        varying vec3 at; varying vec2 slant; varying float crest; ${SKY} ${fogged}
        float shore(vec2 p) { // how far to the next coast, in units
          float near = 1e3;
          for (int i = 0; i < ISLANDS; i++) {
            vec2 d = p - islands[i].xy; float a = atan(d.y, d.x), k = islands[i].w;
            float r = islands[i].z * (1. + .1 * sin(3. * a + k) + .06 * sin(5. * a + 2.3 * k) + .03 * sin(9. * a - k));
            near = min(near, length(d) - r + (i == ISLANDS - 1 ? (1. - risen) * 60. : 0.));
          }
          return near;
        }
        void main() {
          vec3 view = cameraPosition - at; float far = length(view); view /= far;
          float fade = 1. / (1. + far * .035);
          vec2 q = at.xz;
          vec2 rip = (slopes(q * 1.7 + time * .7) * .42 + slopes(q.yx * 4.3 - time).yx * .2) * -1.;
          vec3 n = normalize(vec3(-slant.x - rip.x * fade, 1., -slant.y - rip.y * fade));
          float fresnel = .03 + .97 * pow(1. - max(dot(n, view), 0.), 5.);
          vec3 back = reflect(-view, n); back.y = abs(back.y);
          float coastAt = shore(q);
          // Depth in steps, as on a chart.
          float shallow = exp(-max(coastAt, 0.) * .22), steps = floor(shallow * 5. + .35) / 5.;
          vec3 body = mix(deep, low * .5 + vec3(.0, .05, .05), .25 + max(crest, 0.) * .32);
          body = mix(body, low * .95 + vec3(.02, .1, .1), steps * .62);
          float line = smoothstep(.035, .0, abs(fract(shallow * 5. + .35) - .03) * .5 / max(fwidth(shallow * 5.), .02) * .03);
          body += vec3(.3, .5, .5) * line * .12 * step(.1, shallow);
          vec3 c = mix(body, air(normalize(back)), clamp(fresnel, 0., 1.));
          // The path of light towards the sun, and towards every lamp.
          float glit = pow(max(dot(back, sun), 0.), 240.) * 5. + pow(max(dot(back, sun), 0.), 30.) * .25;
          c += vec3(1., .66, .36) * glit * (1. - night * .6) * smoothstep(-.1, .05, sun.y);
          for (int i = 0; i < ${LAMPS}; i++) {
            vec3 to = lamps[i].xyz - at; float d = length(to);
            float s = pow(max(dot(normalize(back * vec3(1., .6, 1.)), normalize(to * vec3(1., .6, 1.))), 0.), 70.);
            c += glows[i] * lamps[i].w * (s * 5. / (1. + d * .2) + 1.1 / (3. + d * d * .6));
          }
          // Foam: on the crests, along the coast, behind the ship.
          float foam = smoothstep(.55, 1.05, crest + noise(q * 2.3 + time * .4) * .42) * storm * .55;
          float surf = smoothstep(.9, .0, abs(coastAt - .35 - .3 * sin(time * .8 + q.x * .6 + q.y * .4)));
          foam += surf * (.45 + .55 * noise(q * 5. + time * .5)) * .8;
          vec2 rel = q - ship.xy; float cs = cos(ship.z), sn = sin(ship.z);
          vec2 own = vec2(rel.x * cs - rel.y * sn, rel.x * sn + rel.y * cs); // x beside, y ahead
          float behind = smoothstep(3.2, -1., own.y) * smoothstep(-34., -2., own.y);
          float arm = abs(abs(own.x) - 1.05 - max(-own.y, 0.) * .2);
          foam += ship.w * behind * (smoothstep(.95, 0., arm) * .75 + smoothstep(1.5, 0., abs(own.x)) * .55 * smoothstep(-26., -2., own.y)) * (.35 + .75 * noise(q * 3.1 - time * .3));
          c = mix(c, mix(low, vec3(.84, .93, .95), .62) * (1. - night * .5), clamp(foam, 0., 1.) * .8);
          // The grid of the chart, only just.
          vec2 g = abs(fract(q / 10. + .5) - .5) / fwidth(q / 10.);
          c += vec3(.32, .56, .62) * (1. - min(min(g.x, g.y), 1.)) * .07 * smoothstep(120., 20., far);
          c += flash * .05;
          if (ring.w > .01) {
            float d = length(q - ring.xy) - ring.z;
            c += ringColour * ring.w * (smoothstep(.55, 0., abs(d)) * 1.3 + smoothstep(7., 0., -d) * step(d, 0.) * .28);
          }
          c = hazed(c, cameraPosition, at);
          // Before anything happens this is a sheet of paper.
          float edge = length(q - ship.xy) + noise(q * .35) * 5. - alive;
          if (edge > -3.) {
            vec3 paper = mix(vec3(.80, .89, .93), vec3(.58, .77, .85), steps * 1.1) + (noise(q * 9.) - .5) * .03;
            vec2 fineGrid = abs(fract(q / 2. + .5) - .5) / fwidth(q / 2.);
            paper = mix(paper, vec3(.16, .36, .46), (1. - min(min(g.x, g.y), 1.)) * .55 + (1. - min(min(fineGrid.x, fineGrid.y), 1.)) * .1);
            paper = mix(paper, vec3(.16, .36, .46), line * .6 * step(.1, shallow));
            c = mix(c, paper * .66, smoothstep(-.2, .3, edge));
            c += vec3(1., .75, .35) * smoothstep(3., 0., abs(edge)) * .7;
          }
          gl_FragColor = vec4(c, 1.);
        }`,
    }),
  );
  mesh.frustumCulled = false;
  return mesh;
}
