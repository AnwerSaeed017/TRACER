import {
  AdditiveBlending, BoxGeometry, BufferAttribute, BufferGeometry, CanvasTexture, Color, ConeGeometry, CylinderGeometry,
  DoubleSide, ExtrudeGeometry, Group, IcosahedronGeometry, InstancedMesh, LineBasicMaterial, LineSegments, Matrix4, Mesh,
  MeshBasicMaterial, MeshStandardMaterial, Object3D, PlaneGeometry, Quaternion, RepeatWrapping, ShaderMaterial, Shape,
  SRGBColorSpace, Vector3, type BufferGeometry as Geometry, type IUniform, type Material,
} from "three";
import { coast } from "./places";

/* What stands in the world. Everything is made here from boxes, cylinders and outlines: no model is
   loaded, so there is nothing to wait for. */

export const BUFF = new Color("#f0dfa8");
export const LATE = new Color("#ff3f9d");
export const PLAN = new Color("#5cb8ff");
export const WARM = new Color("#ffc46b");

const matt = (color: string, more: object = {}) => new MeshStandardMaterial({ color, roughness: 0.82, metalness: 0.02, ...more });
const PLASTER = matt("#cfdcdf");
const ROOF = matt("#3d5d6c");
const STEEL = matt("#8ba3ad", { metalness: 0.45, roughness: 0.45 });
const DARK = matt("#17303d");
const WOOD = matt("#a98d5b");

function put(into: Object3D, geometry: Geometry, material: Material, x: number, y: number, z: number, turn = 0): Mesh {
  const mesh = new Mesh(geometry, material);
  mesh.position.set(x, y, z);
  mesh.rotation.y = turn;
  mesh.castShadow = mesh.receiveShadow = true;
  into.add(mesh);
  return mesh;
}
const box = (w: number, h: number, d: number) => new BoxGeometry(w, h, d);
const tube = (top: number, bottom: number, h: number, sides = 16) => new CylinderGeometry(top, bottom, h, sides);

/** Repeatable chance: the world looks the same on every visit. */
export function chance(seed: number) {
  let s = seed;
  return () => {
    s = (s * 16807) % 2147483647;
    return (s - 1) / 2147483646;
  };
}

// ------------------------------------------------------------------------------------- land

const LAYERS = ["#8f8a5f", "#b5a877", "#cdbd88", "#dfcf98", "#ecdca6"];
export const STEP = 0.24;

/** Stacked outlines, as a chart draws height. */
export function island([x, z, radius, kind]: [number, number, number, number], layers = 4): Group {
  const group = new Group();
  group.position.set(x, 0, z);
  for (let i = 0; i < layers; i++) {
    const shape = new Shape();
    const size = radius * (1 - i * 0.075 - (i > 2 ? 0.1 * (i - 2) : 0));
    for (let a = 0; a <= 96; a++) {
      const angle = (a / 96) * Math.PI * 2;
      const r = coast(size, kind + i * 0.13, angle);
      // A shape lies in x and y and is laid down flat below, which turns y into -z.
      if (a === 0) shape.moveTo(r * Math.cos(angle), -r * Math.sin(angle));
      else shape.lineTo(r * Math.cos(angle), -r * Math.sin(angle));
    }
    const geometry = new ExtrudeGeometry(shape, { depth: i === 0 ? 2.2 : STEP, bevelEnabled: true, bevelSize: 0.06, bevelThickness: 0.04, bevelSegments: 1 });
    geometry.rotateX(-Math.PI / 2);
    const mesh = new Mesh(geometry, matt(LAYERS[i + 5 - Math.max(layers, 4) - (layers < 4 ? 0 : 1)] ?? LAYERS[4]!));
    mesh.position.y = i === 0 ? -2.2 + STEP : i * STEP;
    mesh.receiveShadow = true;
    group.add(mesh);
  }
  return group;
}

export function trees(places: [number, number, number][], seed: number): Group {
  const group = new Group();
  const next = chance(seed);
  const spots: [number, number, number, number][] = [];
  for (const [x, z, spread] of places)
    for (let i = 0; i < 7; i++) {
      const angle = next() * 7;
      const r = Math.sqrt(next()) * spread;
      spots.push([x + Math.cos(angle) * r, z + Math.sin(angle) * r, 0.55 + next() * 0.6, next()]);
    }
  const crowns = new InstancedMesh(new ConeGeometry(0.3, 1, 7), matt("#ffffff"), spots.length);
  const m = new Matrix4();
  spots.forEach(([x, z, h, tint], i) => {
    m.compose(new Vector3(x, 4 * STEP + h / 2, z), new Quaternion(), new Vector3(0.7 + h * 0.5, h, 0.7 + h * 0.5));
    crowns.setMatrixAt(i, m);
    crowns.setColorAt(i, new Color().setHSL(0.43 + tint * 0.05, 0.3, 0.17 + tint * 0.1));
  });
  crowns.castShadow = true;
  group.add(crowns);
  return group;
}

// -------------------------------------------------------------------------------- buildings

/** Lit windows that belong together, so that a building can go dark or call for help. */
function windows(): MeshBasicMaterial {
  return new MeshBasicMaterial({ color: WARM.clone() });
}

/** Rows of windows on the four sides of a box. */
function glaze(into: Object3D, glass: Material, w: number, h: number, d: number, x: number, y: number, z: number, seed: number, gap = 0.42, lit = 0.74) {
  const next = chance(seed);
  const at: [number, number, number, number][] = [];
  for (let level = 0; level * gap + 0.35 < h - 0.1; level++) {
    const up = y - h / 2 + 0.38 + level * gap;
    for (const [length, half, side] of [[w, d / 2, 0], [d, w / 2, 1]] as const)
      for (let s = -length / 2 + 0.28; s < length / 2 - 0.15; s += gap)
        for (const face of [-1, 1])
          if (next() < lit) at.push(side ? [x + face * (half + 0.012), up, z + s, Math.PI / 2] : [x + s, up, z + face * (half + 0.012), 0]);
  }
  const panes = new InstancedMesh(box(0.2, 0.2, 0.02), glass, at.length);
  const turn = new Quaternion();
  at.forEach(([px, py, pz, angle], i) =>
    panes.setMatrixAt(i, new Matrix4().compose(new Vector3(px, py, pz), turn.setFromAxisAngle(new Vector3(0, 1, 0), angle), new Vector3(1, 1, 1))),
  );
  into.add(panes);
}

export type Building = { group: Group; glass: MeshBasicMaterial };
const GROUND = 4 * STEP;

function building(x: number, z: number, turn: number, make: (into: Group, glass: MeshBasicMaterial) => void): Building {
  const group = new Group();
  group.position.set(x, GROUND - 0.02, z);
  group.rotation.y = turn;
  const glass = windows();
  make(group, glass);
  return { group, glass };
}

export const hospital = () =>
  building(-3.6, -3.2, 0.35, (g, glass) => {
    put(g, box(3.4, 1.5, 1.7), PLASTER, 0, 0.75, 0.2);
    put(g, box(1.5, 3.3, 1.5), PLASTER, -0.5, 1.65, -0.5);
    put(g, box(1.66, 0.12, 1.66), ROOF, -0.5, 3.35, -0.5);
    put(g, box(3.5, 0.1, 1.8), ROOF, 0, 1.55, 0.2);
    glaze(g, glass, 3.4, 1.5, 1.7, 0, 0.75, 0.2, 11);
    glaze(g, glass, 1.5, 3.3, 1.5, -0.5, 1.65, -0.5, 12);
    put(g, tube(0.62, 0.62, 0.06, 28), DARK, 1.1, 1.66, 0.2); // where the helicopter lands
    for (const x of [0.92, 1.28]) put(g, box(0.07, 0.03, 0.5), glass, x, 1.71, 0.2);
    put(g, box(0.3, 0.03, 0.07), glass, 1.1, 1.71, 0.2);
  });

export const pumps = () =>
  building(-4.2, 4.4, -0.5, (g, glass) => {
    put(g, box(2.6, 1.3, 1.6), PLASTER, 0, 0.65, 0);
    for (let i = 0; i < 3; i++) {
      const roof = put(g, tube(0.02, 0.62, 0.55, 4), ROOF, -0.85 + i * 0.86, 1.55, 0, Math.PI / 4);
      roof.scale.z = 1.7;
    }
    glaze(g, glass, 2.6, 1.3, 1.6, 0, 0.65, 0, 21);
    put(g, tube(0.95, 1.05, 0.06, 36), matt("#2f7f95", { roughness: 0.15, metalness: 0.3 }), 2.1, 0.02, 0.9); // the lake
    put(g, tube(0.09, 0.09, 1.5, 8), STEEL, 1.55, 0.3, 0.6).rotation.z = 1.1;
  });

export const works = () =>
  building(-27.4, 15.4, 0.2, (g, glass) => {
    put(g, box(2.9, 1.5, 1.8), PLASTER, 0, 0.75, 0);
    const roof = put(g, tube(0.92, 0.92, 2.95, 20), ROOF, 0, 1.5, 0);
    roof.rotation.z = Math.PI / 2;
    roof.scale.x = 0.55;
    glaze(g, glass, 2.9, 1.5, 1.8, 0, 0.75, 0, 31);
    for (const x of [-1.9, -2.5]) put(g, tube(0.26, 0.26, 1.7), STEEL, x, 0.85, 0.3);
  });

export const factory = () =>
  building(-17, -19, -0.6, (g, glass) => {
    put(g, box(3.4, 1.4, 2.2), PLASTER, 0, 0.7, 0);
    for (let i = 0; i < 4; i++) {
      const tooth = put(g, box(0.1, 0.8, 2.2), ROOF, -1.3 + i * 0.85, 1.7, 0);
      tooth.rotation.z = -0.7;
      const pane = put(g, box(0.04, 0.5, 1.9), glass, -1.02 + i * 0.85, 1.66, 0);
      pane.castShadow = false;
    }
    glaze(g, glass, 3.4, 1.4, 2.2, 0, 0.7, 0, 41, 0.46);
    for (const [x, h] of [[1.5, 3.4], [2.1, 2.7]] as const) {
      put(g, tube(0.16, 0.24, h), PLASTER, x, h / 2, -1.5);
      put(g, tube(0.175, 0.175, 0.16), matt("#b3246f"), x, h - 0.25, -1.5);
    }
  });

/** An open hall: one sees what is on the shelves. */
export function warehouse(x: number, z: number, turn: number): Building {
  return building(x, z, turn, (g, glass) => {
    for (const px of [-1.9, 0, 1.9]) for (const pz of [-1.15, 1.15]) put(g, box(0.12, 1.7, 0.12), STEEL, px, 0.85, pz);
    put(g, box(4.2, 0.12, 2.7), ROOF, 0, 1.76, 0);
    put(g, box(4.1, 0.08, 2.6), DARK, 0, 0.04, 0);
    for (const px of [-1.9, 1.9]) put(g, box(0.06, 0.06, 2.5), glass, px, 1.66, 0);
    for (const pz of [-1.2, 1.2]) put(g, box(3.9, 0.05, 0.05), glass, 0, 1.67, pz);
  });
}

/** Goods as boxes, ten pieces each. */
export function pile(most: number): InstancedMesh {
  const boxes = new InstancedMesh(box(0.34, 0.3, 0.34), matt("#ffffff", { roughness: 0.6 }), most);
  for (let i = 0; i < most; i++) {
    const [column, row, level] = [i % 8, Math.floor(i / 8) % 4, Math.floor(i / 32)];
    boxes.setMatrixAt(i, new Matrix4().setPosition(-1.5 + column * 0.43, 0.25 + level * 0.33, -0.75 + row * 0.46));
    boxes.setColorAt(i, new Color().copy(BUFF).offsetHSL(0, 0, -0.06 + ((i * 7) % 5) * 0.025));
  }
  boxes.castShadow = true;
  return boxes;
}

export function harbour(): Group {
  const g = new Group();
  put(g, box(3.4, 1.1, 9), matt("#90a3a8"), 9.3, 0.28, 4.4);
  put(g, box(3.5, 0.06, 9.1), DARK, 9.3, 0.86, 4.4);
  for (const z of [1.9, 6.6]) {
    // Two cranes, reaching over the ship.
    for (const [dx, dz] of [[-0.6, -0.5], [0.6, -0.5], [-0.6, 0.5], [0.6, 0.5]] as const) put(g, box(0.13, 3.2, 0.13), STEEL, 9.9 + dx, 2.45, z + dz);
    put(g, box(1.5, 0.28, 1.2), matt("#b3246f"), 9.9, 4.1, z);
    put(g, box(5.4, 0.16, 0.26), STEEL, 11.4, 4.35, z);
    put(g, box(0.1, 1.5, 0.1), STEEL, 9.9, 4.9, z);
    put(g, box(0.02, 1.7, 0.02), DARK, 13, 3.45, z);
  }
  const colours = ["#2c6fa6", "#f0dfa8", "#b3246f", "#3d5d6c", "#dce8ea"];
  const next = chance(5);
  for (let i = 0; i < 9; i++) put(g, box(0.5, 0.46, 1.05), matt(colours[Math.floor(next() * 5)]!), 8.2 + (i % 2) * 0.56, 1.12 + (i > 5 ? 0.47 : 0), 1.1 + (i % 6) * 1.2);
  return g;
}

// ------------------------------------------------------------------------------------- ship

export type Ship = { group: Group; cargo: InstancedMesh; lamp: MeshBasicMaterial };

/** A hull along z, the bow ahead. Every container on it is ten of the 400 pieces. */
export function ship(): Ship {
  const group = new Group();
  const outline = new Shape();
  outline.moveTo(-0.95, -3.6);
  outline.lineTo(0.95, -3.6);
  outline.lineTo(1, 1.9);
  outline.quadraticCurveTo(0.95, 3.3, 0, 4.5);
  outline.quadraticCurveTo(-0.95, 3.3, -1, 1.9);
  const hull = new ExtrudeGeometry(outline, { depth: 1.15, bevelEnabled: false, curveSegments: 10 });
  hull.rotateX(Math.PI / 2);
  const p = hull.attributes.position!;
  for (let i = 0; i < p.count; i++) {
    const down = -p.getY(i) / 1.15; // narrower at the keel, and a bow that leans out
    p.setX(i, p.getX(i) * (1 - down * 0.28));
    if (p.getZ(i) > 2) p.setZ(i, p.getZ(i) - down * 0.75 * ((p.getZ(i) - 2) / 2.5));
  }
  hull.computeVertexNormals();
  put(group, hull, matt("#123f58", { roughness: 0.5 }), 0, 0.95, 0);
  const belt = put(group, hull.clone(), matt("#b3246f", { roughness: 0.6 }), 0, 0.28, 0);
  belt.scale.set(1.015, 0.42, 1.002);
  put(group, box(1.8, 0.05, 5.4), WOOD, 0, 0.96, -0.8);
  const lamp = new MeshBasicMaterial({ color: WARM.clone().multiplyScalar(1.6) });
  put(group, box(1.6, 1.5, 0.9), PLASTER, 0, 1.7, -3);
  put(group, box(2, 0.3, 0.7), PLASTER, 0, 2.45, -2.95);
  put(group, box(1.9, 0.14, 0.04), lamp, 0, 2.5, -2.58);
  glaze(group, lamp, 1.6, 1.4, 0.9, 0, 1.65, -3, 51, 0.36);
  put(group, tube(0.2, 0.24, 0.7), matt("#b3246f"), 0, 2.85, -3.25);
  put(group, tube(0.03, 0.04, 1.3, 6), STEEL, 0, 1.6, 3.6);
  for (const [x, y, z] of [[0, 2.3, 3.6], [0, 3.35, -3.25]] as const) put(group, new IcosahedronGeometry(0.09, 1), lamp, x, y, z);

  const cargo = new InstancedMesh(box(0.4, 0.4, 0.86), matt("#ffffff", { roughness: 0.65 }), 40);
  const colours = ["#2c6fa6", "#f0dfa8", "#d9e6e8", "#3d7d8f", "#b3246f", "#e5c968"].map((c) => new Color(c));
  const next = chance(9);
  for (let i = 0; i < 40; i++) {
    const [column, row, level] = [i % 4, Math.floor(i / 4) % 5, Math.floor(i / 20)];
    cargo.setMatrixAt(i, new Matrix4().setPosition(-0.63 + column * 0.42, 1.2 + level * 0.42, -1.95 + row * 0.92));
    cargo.setColorAt(i, colours[Math.floor(next() * colours.length)]!);
  }
  cargo.castShadow = true;
  group.add(cargo);
  return { group, cargo, lamp };
}

/** The same ship as one may see it in three days: nothing but its outline in light. */
export function ghost(of: Group): { group: Group; material: ShaderMaterial } {
  const material = new ShaderMaterial({
    uniforms: { seen: { value: 0 }, colour: { value: new Color("#9fe3ff") }, time: { value: 0 } },
    transparent: true,
    depthWrite: false,
    blending: AdditiveBlending,
    vertexShader: /* glsl */ `varying vec3 n, v; varying float up;
      void main() {
        mat4 m = modelMatrix;
        #ifdef USE_INSTANCING
          m = m * instanceMatrix;
        #endif
        vec4 w = m * vec4(position, 1.); n = normalize(mat3(m) * normal); v = normalize(cameraPosition - w.xyz); up = w.y;
        gl_Position = projectionMatrix * viewMatrix * w; }`,
    fragmentShader: /* glsl */ `varying vec3 n, v; varying float up; uniform float seen, time; uniform vec3 colour;
      void main() { float rim = pow(1. - abs(dot(normalize(n), normalize(v))), 1.6); float scan = .75 + .25 * sin(up * 16. - time * 3.);
        gl_FragColor = vec4(colour * (rim * 1.1 + .1) * scan, seen); }`,
  });
  const group = of.clone(true);
  group.traverse((o) => {
    if (o instanceof Mesh) {
      o.material = material;
      o.castShadow = o.receiveShadow = false;
    }
  });
  return { group, material };
}

// ------------------------------------------------------------------------------- lighthouse

export type Lighthouse = { group: Group; lamp: MeshBasicMaterial; beam: Group; strength: IUniform<number>[] };

export function lighthouse(): Lighthouse {
  const group = new Group();
  put(group, tube(1.5, 1.9, 1.1, 9), matt("#7f8a86"), 0, 0.3, 0);
  let y = 0.8;
  for (let i = 0; i < 5; i++) {
    const [low, high] = [0.74 - i * 0.075, 0.74 - (i + 1) * 0.075];
    put(group, tube(high, low, 1.02, 28), i % 2 ? matt("#b3246f") : matt("#eef4f4"), 0, y + 0.51, 0);
    y += 1.02;
  }
  put(group, tube(0.66, 0.5, 0.14, 28), DARK, 0, y + 0.05, 0);
  const lamp = new MeshBasicMaterial({ color: new Color("#fff1c9").multiplyScalar(2.4) });
  put(group, tube(0.27, 0.27, 0.62, 20), lamp, 0, y + 0.45, 0);
  for (let i = 0; i < 6; i++) put(group, box(0.04, 0.66, 0.04), DARK, Math.cos(i * 1.047) * 0.36, y + 0.45, Math.sin(i * 1.047) * 0.36);
  put(group, new ConeGeometry(0.5, 0.42, 24), matt("#b3246f"), 0, y + 0.98, 0);

  const strength: IUniform<number>[] = [];
  const beam = new Group();
  beam.position.y = y + 0.45;
  for (const back of [false, true]) {
    const reach = back ? 26 : 92;
    const cone = new CylinderGeometry(back ? 2.2 : 5.2, 0.16, reach, 40, 1, true);
    cone.rotateX(Math.PI / 2).translate(0, 0, reach / 2);
    if (back) cone.rotateY(Math.PI);
    const uniforms = { strength: { value: back ? 0.35 : 1 }, reach: { value: reach } };
    strength.push(uniforms.strength);
    const mesh = new Mesh(
      cone,
      new ShaderMaterial({
        uniforms,
        transparent: true,
        depthWrite: false,
        side: DoubleSide,
        blending: AdditiveBlending,
        vertexShader: `varying float far; varying vec3 n, v; uniform float reach;
          void main() { far = length(position) / reach; vec4 w = modelMatrix * vec4(position, 1.); n = normalize(mat3(modelMatrix) * normal); v = normalize(cameraPosition - w.xyz); gl_Position = projectionMatrix * viewMatrix * w; }`,
        fragmentShader: `varying float far; varying vec3 n, v; uniform float strength;
          void main() { float soft = pow(abs(dot(normalize(n), normalize(v))), 2.2); gl_FragColor = vec4(vec3(1., .92, .7) * soft * pow(max(1. - far, 0.), 1.7) * .5 * strength, 1.); }`,
      }),
    );
    mesh.frustumCulled = false;
    beam.add(mesh);
  }
  group.add(beam);
  return { group, lamp, beam, strength };
}

/** A letter, folded for the journey. */
export function paperPlane(): Mesh {
  const geometry = new BufferGeometry();
  const [nose, left, right, keel, tail] = [[0, 0, 1.5], [-0.8, 0.12, -0.9], [0.8, 0.12, -0.9], [0, -0.42, -0.9], [0, 0.02, -0.9]];
  geometry.setAttribute("position", new BufferAttribute(new Float32Array([nose, left, tail, nose, tail, right, nose, tail, keel].flat() as number[]), 3));
  geometry.computeVertexNormals();
  return new Mesh(geometry, new MeshStandardMaterial({ color: "#ffffff", emissive: "#fff1c9", emissiveIntensity: 0.75, side: DoubleSide, roughness: 0.9 }));
}

// ---------------------------------------------------------------------------------- weather

export function rain(count: number): LineSegments {
  const next = chance(3);
  const points = new Float32Array(count * 6);
  for (let i = 0; i < count; i++) {
    const [x, y, z] = [(next() - 0.5) * 70, next() * 34, (next() - 0.5) * 70];
    points.set([x, y, z, x + 0.12, y + 0.95, z + 0.06], i * 6);
  }
  const geometry = new BufferGeometry().setAttribute("position", new BufferAttribute(points, 3));
  const lines = new LineSegments(geometry, new LineBasicMaterial({ color: "#a9d4e6", transparent: true, opacity: 0.3, depthWrite: false }));
  lines.frustumCulled = false;
  return lines;
}

/** A soft round light around a lamp. */
export function halo(): (size: number, color: Color) => Mesh {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 128;
  const draw = canvas.getContext("2d")!;
  const fade = draw.createRadialGradient(64, 64, 0, 64, 64, 64);
  fade.addColorStop(0, "rgba(255,255,255,1)");
  for (const [at, light] of [[0.12, 0.5], [0.25, 0.24], [0.45, 0.09], [0.7, 0.02]] as const) fade.addColorStop(at, `rgba(255,255,255,${light})`);
  fade.addColorStop(1, "rgba(255,255,255,0)");
  draw.fillStyle = fade;
  draw.fillRect(0, 0, 128, 128);
  const map = new CanvasTexture(canvas);
  map.colorSpace = SRGBColorSpace;
  map.wrapS = map.wrapT = RepeatWrapping;
  return (size, color) => {
    const mesh = new Mesh(
      new PlaneGeometry(size, size),
      new MeshBasicMaterial({ map, color, transparent: true, depthWrite: false, blending: AdditiveBlending }),
    );
    mesh.userData.faces = true; // turned towards the camera in every frame
    return mesh;
  };
}

// --------------------------------------------------------------------------- one's own island

/** What a company gets, in the order in which it is connected. */
export function ownIsland(): { group: Group; parts: Group[]; glass: MeshBasicMaterial } {
  const group = new Group();
  const glass = windows();
  const part = (make: (g: Group) => void) => {
    const g = new Group();
    make(g);
    group.add(g);
    return g;
  };
  const top = 3 * STEP + 0.02;
  const parts = [
    // the rules: a town hall with a flag
    part((g) => {
      put(g, box(1.7, 1, 1.3), PLASTER, 2.1, top + 0.5, 1.9);
      put(g, tube(0.02, 1.25, 0.6, 4), ROOF, 2.1, top + 1.3, 1.9, Math.PI / 4);
      glaze(g, glass, 1.7, 1, 1.3, 2.1, top + 0.5, 1.9, 61, 0.4, 1);
      put(g, tube(0.03, 0.03, 1.6, 6), STEEL, 3.5, top + 0.8, 2.6);
      put(g, box(0.6, 0.36, 0.02), matt("#b3246f", { side: DoubleSide }), 3.8, top + 1.4, 2.6);
    }),
    // reading: a pier to the sea
    part((g) => {
      for (let i = 0; i < 9; i++) put(g, box(0.52, 0.1, 1.5), WOOD, -7 - i * 0.58, 0.72, -1);
      for (let i = 0; i < 5; i++) for (const z of [-1.6, -0.4]) put(g, tube(0.08, 0.08, 2, 8), DARK, -7 - i * 1.15, -0.1, z);
    }),
    // what arrived: a full warehouse
    part((g) => {
      const hall = warehouse(0, 0, 0);
      hall.group.position.set(-1.9, top, -0.9);
      const goods = pile(28);
      hall.group.add(goods);
      g.add(hall.group);
    }),
    // a real case: the lighthouse
    part((g) => {
      const tower = lighthouse();
      tower.group.scale.setScalar(0.62);
      tower.group.position.set(3.3, top - 0.1, -3.4);
      tower.beam.userData.turns = true;
      g.add(tower.group);
    }),
    // the mailbox: a mast
    part((g) => {
      put(g, tube(0.05, 0.14, 3.2, 6), STEEL, -2.6, top + 1.6, 3.4);
      for (const [r, y] of [[0.5, 2.5], [0.36, 2.9]] as const) put(g, tube(r, r, 0.03, 24), glass, -2.6, top + y, 3.4);
    }),
    // writing: a bridge of light to the harbour
    part((g) => {
      for (let i = 0; i < 26; i++) {
        const t = i / 25;
        const plank = put(g, box(1.1, 0.07, 0.7), new MeshBasicMaterial({ color: PLAN.clone().multiplyScalar(0.8) }), -5.4 - t * 11.5, 0.9 + Math.sin(t * Math.PI) * 2.6, -4.5 - t * 15.5);
        plank.rotation.y = -0.64;
        plank.castShadow = false;
      }
    }),
  ];
  return { group, parts, glass };
}
