import {
  ACESFilmicToneMapping, Color, DirectionalLight, Group, HalfFloatType, HemisphereLight, InstancedMesh, MathUtils, Mesh,
  MeshBasicMaterial, PCFShadowMap, PerspectiveCamera, PointLight, Raycaster, Scene, ShaderMaterial,
  SphereGeometry, Vector2, Vector3, Timer, Vector4, WebGLRenderer, WebGLRenderTarget, type LineSegments,
} from "three";
import { EffectComposer } from "three/addons/postprocessing/EffectComposer.js";
import { OutputPass } from "three/addons/postprocessing/OutputPass.js";
import { RenderPass } from "three/addons/postprocessing/RenderPass.js";
import { UnrealBloomPass } from "three/addons/postprocessing/UnrealBloomPass.js";
import { heading, ISLANDS, LIGHTHOUSE, onTheWay, OWN, SPOTS, type Spot } from "./places";
import { makeSea, makeSky, shared, waterAt } from "./sea";
import { Thread, type Tone } from "./threads";
import * as things from "./things";

/* The world behind the introduction. It knows nothing about plans: it is told who waits, what goes
   where and how far somebody has read, and shows it. */

export type Customer = "hospital" | "pumps" | "works";
export type Goods = { from: Spot; to: Customer; boxes: number; tone: Tone; day: number };
export type View = {
  daysLate: number;
  boxes: { stock: number; far: number };
  goods: Goods[];
  /** When an order is due and complete, in days from today. */
  customers?: Record<Customer, { due: number; complete: number }>;
  futures: number[]; // days late in each of them
  otherGone: boolean;
  carriedOut: boolean;
  stands: boolean[]; // the parts of one's own island, see PARTS
};
export type Told = { onDrag: (daysLate: number) => void; onDay: (day: number) => void; onReady: () => void };

/** Days until the ship would have arrived. */
export const PLANNED = 3;
const LAST_CHAPTER = 7;

type Mood = { sun: [number, number, number]; night: number; storm: number; high: string; low: string; deep: string; light: number };
const DUSK: Mood = { sun: [0.62, 0.05, -0.78], night: 0.55, storm: 1.25, high: "#0a2433", low: "#3b6c7c", deep: "#04161f", light: 0.9 };
const NIGHT: Mood = { sun: [-0.5, 0.62, -0.6], night: 1, storm: 0.9, high: "#061824", low: "#1d4c5e", deep: "#031119", light: 1.1 };
const DAWN: Mood = { sun: [-0.34, 0.13, -0.93], night: 0.12, storm: 0.6, high: "#1d5f86", low: "#7fb0bb", deep: "#06303f", light: 3 };
const MOODS = [DUSK, NIGHT, NIGHT, NIGHT, NIGHT, NIGHT, NIGHT, DAWN];

const v = (x: number, y: number, z: number) => new Vector3(x, y, z);
/** From where one looks, and at what. The first is next to the ship, wherever that is. */
const SHOTS: [Vector3, Vector3][] = [
  [v(-7.6, 2.5, -9.8), v(0.2, 2.1, 5)],
  [v(-1.5, 9.6, 6.5), v(20, 5.6, -15)],
  [v(-10, 27, 40), v(-3, 0, -3)],
  [v(-12.5, 7.4, -15), v(-1, 0.6, -1)], // beside the way of the ship, see look()
  [v(-42, 23, 35), v(-10, -4, 4)],
  [v(4, 15, 29), v(-6, 1, 1)],
  [v(-28, 8, -32), v(-10, 1.5, -10)],
  [v(44, 7, 48), v(30, 2.4, 31)],
];

export class World {
  private readonly renderer: WebGLRenderer;
  private readonly composer: EffectComposer;
  private readonly bloom: UnrealBloomPass;
  private readonly scene = new Scene();
  private readonly camera = new PerspectiveCamera(42, 1, 0.3, 1400);
  private readonly timer = new Timer();
  private readonly sea = shared();
  private readonly water: Mesh;
  private readonly sunlight = new DirectionalLight("#ffffff", 1);
  private readonly skylight = new HemisphereLight("#7fb2c6", "#16303c", 0.7);
  private readonly ship = things.ship();
  private readonly ghosts = [0, 1, 2].map(() => things.ghost(this.ship.group));
  private readonly tower = things.lighthouse();
  private readonly own = things.ownIsland();
  private readonly rain: LineSegments = things.rain(1400);
  private readonly stock = things.pile(20);
  private readonly far = things.pile(15);
  private readonly buildings = {
    hospital: things.hospital(), pumps: things.pumps(), works: things.works(), delta: things.factory(),
    near: things.warehouse(3.4, 2.6, 0.25), far: things.warehouse(-22.5, 11, -0.3),
  };
  private readonly lamps: { at: Vector3; color: Color; power: number; light: PointLight; halo: Mesh }[] = [];
  private readonly threads = new Map<string, Thread>();
  private leaving: Thread[] = [];
  private readonly shipAt = v(0, 0, 0);
  private readonly anchor = v(0, 0, 0); // where threads leave the ship
  private readonly eye = v(0, 0, 0);
  private readonly aim = v(0, 0, 0);
  private readonly pointer = new Vector2(0, 0);
  private readonly ray = new Raycaster();
  private readonly grip = new Mesh(new SphereGeometry(5.4, 12, 8), new MeshBasicMaterial({ visible: false }));
  private readonly size = { width: 1, height: 1 };
  private view: View | null = null;
  private away = 0; // days until the ship arrives, as shown
  private chapter = 0;
  private asked = 0;
  private day = -1;
  private told = -1;
  private risen = 0;
  private readonly letter = things.paperPlane();
  private ringing = 9; // seconds since the last ring on the water
  private readonly ringFrom = v(0, 0, 0);
  private readonly served = new Set<Customer>();
  private opening = 0; // seconds since the curtain rose
  private readonly grown = [0, 0, 0, 0, 0, 0];
  private held = false;
  private frame = 0;
  private count = -1;
  private slow = 0;
  private measured = 0;
  private sharp = Math.min(devicePixelRatio, 1.5);
  private first = true;
  private readonly still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  private readonly leave = new AbortController();

  /** Throws if the browser cannot draw in three dimensions. */
  constructor(private readonly canvas: HTMLCanvasElement, private readonly told_: Told, private readonly labels: () => Iterable<HTMLElement>, private readonly voyage: boolean) {
    if (!voyage) {
      this.asked = LAST_CHAPTER; // only one's own island
      this.opening = 99;
    }
    this.renderer = new WebGLRenderer({ canvas, antialias: false, powerPreference: "high-performance" });
    this.renderer.toneMapping = ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.15;
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = PCFShadowMap;
    this.renderer.shadowMap.autoUpdate = false;
    const target = new WebGLRenderTarget(1, 1, { type: HalfFloatType, samples: 2 });
    this.composer = new EffectComposer(this.renderer, target);
    this.bloom = new UnrealBloomPass(new Vector2(1, 1), 0.5, 0.7, 0.8);
    this.composer.addPass(new RenderPass(this.scene, this.camera));
    this.composer.addPass(this.bloom);
    this.composer.addPass(new OutputPass());

    this.water = makeSea(this.sea, matchMedia("(min-width: 900px)").matches);
    this.build();
    this.listen();
    this.resize();
    this.frame = requestAnimationFrame(this.tick);
  }

  show(view: View) {
    const before = this.view;
    this.view = view;
    if (!before) this.away = PLANNED + view.daysLate + 3; // comes sailing in
    if (view.carriedOut !== before?.carriedOut) {
      this.day = view.carriedOut ? 0 : -1;
      this.served.clear();
    }
    if (before && before.daysLate !== view.daysLate) this.ring(this.shipAt, things.LATE);
    else if (view.carriedOut && !before?.carriedOut) this.ring(LIGHTHOUSE, things.WARM);
    else if (view.otherGone && !before?.otherGone) this.ring(SPOTS.delta, things.LATE);
    const wanted = new Set<string>();
    view.goods.forEach((g) => {
      const key = keyOf(g);
      wanted.add(key);
      if (this.threads.has(key)) return;
      const from = g.from === "ship" ? this.anchor : SPOTS[g.from];
      const thread = new Thread(key, from, SPOTS[g.to], g.boxes, g.tone);
      this.threads.set(key, thread);
      this.scene.add(thread.group);
    });
    for (const [key, thread] of this.threads)
      if (!wanted.has(key)) {
        thread.leave();
        this.threads.delete(key);
        this.leaving.push(thread);
      }
  }

  /** Something was worked out or has happened: it goes over the water. */
  private ring(from: Vector3, color: Color) {
    this.ringing = 0;
    this.ringFrom.copy(from);
    (this.sea.ringColour!.value as Color).copy(color);
  }

  /** How far somebody has read: 2.5 is halfway between the third part and the fourth. */
  travel(chapter: number) {
    this.asked = Math.min(LAST_CHAPTER, Math.max(0, chapter));
  }

  dispose() {
    cancelAnimationFrame(this.frame);
    this.leave.abort();
    this.scene.traverse((o) => {
      if (!(o instanceof Mesh)) return;
      o.geometry.dispose();
      for (const m of [o.material].flat()) m.dispose();
    });
    this.composer.dispose();
    this.renderer.dispose();
  }

  // --------------------------------------------------------------------------- building

  private build() {
    const { scene } = this;
    const glow = things.halo();
    scene.add(makeSky(this.sea), this.water, this.skylight, this.sunlight, this.sunlight.target);
    this.sunlight.castShadow = true;
    this.sunlight.shadow.mapSize.set(2048, 2048);
    Object.assign(this.sunlight.shadow.camera, { left: -46, right: 46, top: 46, bottom: -46, near: 1, far: 190 });
    this.sunlight.shadow.bias = -0.0006;
    this.sunlight.shadow.normalBias = 0.09;

    for (const where of ISLANDS.slice(0, 3)) scene.add(things.island(where));
    scene.add(things.trees([[-7, 0.4, 1.6], [0, -6.2, 1.7], [-1.5, 7, 1.3], [5, -3, 1.1], [1, 0, 0.9]], 7));
    scene.add(things.trees([[-26, 9.8, 1.3], [-21, 16, 1.4]], 17), things.trees([[-19.6, -17, 1], [-14.5, -21.5, 1]], 27));
    for (const b of Object.values(this.buildings)) scene.add(b.group);
    this.buildings.near.group.add(this.stock);
    this.buildings.far.group.add(this.far);
    scene.add(things.harbour());
    this.tower.group.position.set(LIGHTHOUSE.x, 0.2, LIGHTHOUSE.z);
    scene.add(this.tower.group, this.ship.group, this.rain, this.letter);
    this.grip.position.y = 1.4;
    this.ship.group.add(this.grip);
    for (const g of this.ghosts) scene.add(g.group);

    const ownLand = things.island([0, 0, ISLANDS[3]![2], ISLANDS[3]![3]], 3);
    this.own.group.add(ownLand, things.trees([[-4.6, -3, 1], [4.6, 1.8, 0.8], [0.6, -4.4, 1.1]], 37));
    this.own.group.children.at(-1)!.position.y = -things.STEP;
    this.own.group.position.copy(OWN);
    scene.add(this.own.group);

    const lamp = (at: Vector3, color: Color, size: number) => {
      const light = new PointLight(color, 0, 17, 1.6);
      light.position.copy(at);
      const halo = glow(size, color.clone());
      halo.position.copy(at);
      scene.add(light, halo);
      this.lamps.push({ at, color: color.clone(), power: 0, light, halo });
    };
    lamp(LIGHTHOUSE, new Color("#ffedc0"), 9);
    for (const name of ["hospital", "pumps", "works", "delta"] as const) lamp(SPOTS[name], things.WARM.clone(), 7);
    lamp(SPOTS.stock, things.WARM.clone(), 5);
    lamp(v(0, 0, 0), things.WARM.clone(), 2.4); // the ship
    lamp(OWN.clone().setY(3.4), things.WARM.clone(), 9);
  }

  private listen() {
    const { signal } = this.leave;
    // The camera goes with the ship, so a pull is measured on the screen: along the way of the ship
    // as it was seen when it was taken hold of.
    const grasp = { x: 0, y: 0, days: 0, along: new Vector2() };
    const aimAt = (e: PointerEvent | Touch) => {
      const r = this.canvas.getBoundingClientRect();
      this.pointer.set(((e.clientX - r.left) / r.width) * 2 - 1, 1 - ((e.clientY - r.top) / r.height) * 2);
      this.ray.setFromCamera(this.pointer, this.camera);
    };
    const onShip = () => this.chapter < 3.6 && this.ray.intersectObject(this.grip).length > 0;
    new ResizeObserver(() => this.resize()).observe(this.canvas);
    addEventListener("pointermove", (e) => {
      aimAt(e);
      if (!this.held) {
        this.canvas.style.cursor = onShip() ? "grab" : "";
        return;
      }
      const pulled = (e.clientX - grasp.x) * grasp.along.x + (e.clientY - grasp.y) * grasp.along.y;
      const days = MathUtils.clamp(Math.round(grasp.days + pulled), 2, 14);
      if (days !== this.view?.daysLate) this.told_.onDrag(days);
    }, { signal });
    this.canvas.addEventListener("pointerdown", (e) => {
      aimAt(e);
      if (!onShip()) return;
      this.held = true;
      const [from, to] = [0, 1].map((further) => {
        onTheWay(this.away + further, P).project(this.camera);
        return new Vector2((P.x * this.size.width) / 2, (-P.y * this.size.height) / 2);
      }) as [Vector2, Vector2];
      const way = to.sub(from);
      const perDay = MathUtils.clamp(way.length(), 24, 46); // pixels
      grasp.along.copy(way.normalize().divideScalar(perDay));
      Object.assign(grasp, { x: e.clientX, y: e.clientY, days: this.view?.daysLate ?? 7 });
      this.canvas.setPointerCapture(e.pointerId);
      this.canvas.style.cursor = "grabbing";
    }, { signal });
    for (const end of ["pointerup", "pointercancel"] as const) addEventListener(end, () => (this.held = false), { signal });
    // A finger on the ship moves the ship, anywhere else it moves the page.
    this.canvas.addEventListener("touchstart", (e) => {
      aimAt(e.touches[0]!);
      if (onShip()) e.preventDefault();
    }, { signal, passive: false });
  }

  private resize() {
    const { clientWidth: width, clientHeight: height } = this.canvas;
    if (!width || !height) return;
    Object.assign(this.size, { width, height });
    this.renderer.setPixelRatio(this.sharp);
    this.renderer.setSize(width, height, false);
    this.composer.setPixelRatio(this.sharp);
    this.composer.setSize(width, height);
    this.bloom.setSize((width * this.sharp) / 2, (height * this.sharp) / 2); // glow is soft anyway
    this.camera.aspect = width / height;
    this.camera.fov = width < height ? 58 : 42;
    // What is shown stands beside the words, or above them on a phone.
    if (!this.voyage) return this.camera.updateProjectionMatrix();
    const wide = width > 860;
    this.camera.setViewOffset(width, height, wide ? -width * 0.17 : 0, wide ? 0 : height * 0.2, width, height);
  }

  // ------------------------------------------------------------------------- every frame

  private readonly tick = () => {
    this.frame = requestAnimationFrame(this.tick);
    this.timer.update();
    const dt = Math.min(this.timer.getDelta(), 0.1);
    this.adapt(dt);
    const time = (this.sea.time!.value += dt * (this.still ? 0.3 : 1));
    const ease = (speed: number) => (this.first || this.still ? 1 : 1 - Math.exp(-dt * speed));
    this.chapter += (this.asked - this.chapter) * ease(3.4);
    this.passTime(dt);
    this.sail(time, ease(this.held ? 9 : 2.2));
    this.signal(dt, time);
    this.look(dt, time, ease(5));
    this.light(time);
    for (const thread of this.threads.values()) thread.frame(dt, time);
    this.leaving = this.leaving.filter((thread) => {
      if (thread.frame(dt, time)) return true;
      this.scene.remove(thread.group);
      thread.dispose();
      return false;
    });
    this.place();
    this.renderer.shadowMap.needsUpdate = ++this.count % 4 === 0; // the sun is in no hurry
    this.composer.render(dt);
    if (this.first && this.view) {
      this.first = false;
      this.told_.onReady();
    }
  };

  /** A weaker computer gets fewer pixels, and then no glow, instead of a slow picture. */
  private adapt(dt: number) {
    if (document.hidden || this.first) return;
    this.slow += dt;
    if (++this.measured < 45) return;
    const average = this.slow / this.measured;
    this.slow = this.measured = 0;
    if (average < 0.027) return;
    if (this.sharp > 0.8) {
      this.sharp = Math.max(0.75, this.sharp * 0.8);
      this.resize();
    } else if (this.bloom.enabled) {
      this.bloom.enabled = false;
      this.sunlight.castShadow = false;
    }
  }

  private passTime(dt: number) {
    const customers = this.view?.customers;
    if (!customers || !this.view?.carriedOut || this.day < 0) return;
    const last = Math.max(...Object.values(customers).map((c) => c.complete)) + 0.6;
    this.day = Math.min(last, this.day + dt * (this.still ? 4 : 1.15));
    if (Math.floor(this.day) !== this.told) this.told_.onDay((this.told = Math.floor(this.day)));
    for (const [name, c] of Object.entries(customers) as [Customer, { complete: number }][])
      if (this.day >= c.complete && !this.served.has(name)) {
        this.served.add(name);
        this.ring(SPOTS[name], things.WARM);
      }
  }

  private signal(dt: number, time: number) {
    // The chart turns into a sea, outwards from the ship.
    this.opening = this.still ? 99 : this.opening + dt;
    this.sea.alive!.value = this.opening > 8 ? 9999 : Math.max(0, this.opening - 0.9) ** 2.6 * 5.5;
    this.ringing += dt;
    const ring = this.sea.ring!.value as Vector4;
    ring.set(this.ringFrom.x, this.ringFrom.z, this.ringing * 30, this.still ? 0 : Math.max(0, 1 - this.ringing / 2.6) ** 1.5);
    // The letter flies from the ship to the lighthouse.
    const t = (time * 0.16) % 1;
    const near = 1 - Math.min(1, Math.abs(this.chapter - 1) * 2);
    this.letter.visible = near > 0.02;
    const fly = (at: number, into: Vector3) => {
      into.lerpVectors(this.anchor, LIGHTHOUSE, at);
      into.y += Math.sin(at * Math.PI) * 5 + Math.sin(at * 19) * 0.35;
      return into;
    };
    fly(t, this.letter.position);
    this.letter.lookAt(fly(Math.min(1, t + 0.02), P));
    this.letter.rotateZ(Math.sin(t * 24) * 0.35);
    this.letter.scale.setScalar(near * Math.min(1, t * 12, (1 - t) * 14) * 1.15);
  }

  private sail(time: number, ease: number) {
    const late = this.view?.daysLate ?? 7;
    const running = this.day >= 0 ? this.day : 0;
    const wanted = Math.max(0, PLANNED + late - running);
    this.away += (wanted - this.away) * ease;
    const storm = this.sea.storm!.value as number;
    const float = (of: Group, days: number) => {
      onTheWay(days, P);
      const turn = heading(days);
      const [s, c] = [Math.sin(turn), Math.cos(turn)];
      const at = (ahead: number, beside: number) => waterAt(P.x + s * ahead + c * beside, P.z + c * ahead - s * beside, time, storm);
      const [bow, stern, left, right] = [at(3.4, 0), at(-3.4, 0), at(0, -1), at(0, 1)];
      of.position.set(P.x, (bow + stern + left + right) / 4 + 0.02, P.z);
      of.rotation.set(0, turn, 0, "YXZ");
      of.rotation.x = -Math.atan2(bow - stern, 6.8) * 0.8;
      of.rotation.z = Math.atan2(left - right, 2) * -0.45;
    };
    float(this.ship.group, this.away);
    this.shipAt.copy(this.ship.group.position);
    this.anchor.set(this.shipAt.x, this.shipAt.y + 2.2, this.shipAt.z);
    const moving = MathUtils.clamp(Math.abs(wanted - this.away) * 0.5 + 0.45, 0, 1) * MathUtils.smoothstep(this.away, 0.1, 1.5);
    (this.water.material as ShaderMaterial).uniforms.ship!.value.set(this.shipAt.x, this.shipAt.z, heading(this.away), moving);
    this.rain.position.set(this.shipAt.x, -((time * 21) % 17), this.shipAt.z);

    const near = 1 - Math.min(1, Math.abs(this.chapter - 3) * 1.8);
    this.ghosts.forEach((g, i) => {
      const days = this.view?.futures[i];
      g.group.visible = near > 0.01 && days !== undefined;
      if (!g.group.visible) return;
      g.material.uniforms.seen!.value = near * 0.85;
      g.material.uniforms.time!.value = time;
      float(g.group, this.away + (days! - late) * MathUtils.smoothstep(near, 0, 1));
    });
  }

  private look(dt: number, time: number, ease: number) {
    const i = Math.min(LAST_CHAPTER - 1, Math.floor(this.chapter));
    const t = MathUtils.smootherstep(this.chapter - i, 0.12, 0.88);
    const shot = (n: number, which: 0 | 1, into: Vector3) => {
      into.copy(SHOTS[n]![which]);
      if (n === 0) into.applyAxisAngle(UP, heading(this.away)).add(P.copy(this.shipAt).multiply(FLAT));
      const due = PLANNED + (this.view?.daysLate ?? 7);
      if (n === 3) into.add(onTheWay(due + (which ? 0.5 : -3.8), P));
      if (n === 1 && which === 1) into.lerp(this.shipAt, 0.35);
      return into;
    };
    const eye = shot(i, 0, A).lerp(shot(i + 1, 0, B), t);
    eye.y += Math.sin(t * Math.PI) * 5; // over the water, not through it
    const aim = shot(i, 1, C).lerp(shot(i + 1, 1, D), t);
    if (!this.still) {
      // It breathes, and leans towards the pointer.
      const side = P.subVectors(aim, eye).cross(UP).normalize();
      const reach = eye.distanceTo(aim) * 0.035;
      eye.addScaledVector(side, this.pointer.x * reach + Math.sin(time * 0.21) * reach * 0.6);
      eye.y += -this.pointer.y * reach * 0.5 + Math.sin(time * 0.17) * reach * 0.25;
    }
    const portrait = this.size.width < this.size.height ? 1.32 : 1;
    eye.sub(aim).multiplyScalar(portrait).add(aim);
    eye.y = Math.max(eye.y, waterAt(eye.x, eye.z, time, this.sea.storm!.value as number) + 1.1);
    this.eye.lerp(eye, this.first ? 1 : ease);
    this.aim.lerp(aim, this.first ? 1 : ease);
    // It begins high above, as one looks at a chart.
    const down = MathUtils.smootherstep(this.opening, 0.7, 5);
    this.camera.position.lerpVectors(P.copy(this.shipAt).add(ABOVE), this.eye, down);
    this.camera.up.set(0, 1, 0).lerp(NORTH, (1 - down) ** 3).normalize();
    this.camera.lookAt(C.copy(this.shipAt).lerp(this.aim, down));
    this.camera.updateMatrixWorld();

    this.risen += (MathUtils.smoothstep(this.chapter, 6.3, 6.95) - this.risen) * Math.min(1, dt * 3);
    this.own.group.position.y = -7 * (1 - this.risen);
    this.own.group.visible = this.risen > 0.01;
    (this.water.material as ShaderMaterial).uniforms.risen!.value = this.risen;
    this.own.parts.forEach((part, n) => {
      const up = (this.grown[n]! += ((this.view?.stands[n] ? 1 : 0) - this.grown[n]!) * Math.min(1, dt * 3.5));
      part.visible = up > 0.01;
      part.scale.setScalar(0.001 + back(up));
      part.traverse((o) => void (o.userData.turns && (o.rotation.y = time * 0.5)));
    });
  }

  private light(time: number) {
    const i = Math.min(LAST_CHAPTER - 1, Math.floor(this.chapter));
    const t = MathUtils.smoothstep(this.chapter - i, 0.1, 0.9);
    const [a, b] = [MOODS[i]!, MOODS[i + 1]!];
    const mix = (x: number, y: number) => x + (y - x) * t;
    // While a plan is carried out, mornings and nights go by.
    const passing = this.day >= 0 && this.chapter > 4.4 && this.chapter < 5.6 ? 0.5 - 0.5 * Math.cos(this.day * Math.PI * 2) : 0;
    const noon = passing * 0.42;
    this.sea.night!.value = mix(a.night, b.night) * (1 - noon);
    this.sea.storm!.value = mix(a.storm, b.storm);
    (this.sea.sun!.value as Vector3).set(...a.sun).lerp(A.set(...b.sun), t).normalize();
    for (const [name, x, y] of [["high", a.high, b.high], ["low", a.low, b.low], ["deep", a.deep, b.deep]] as const)
      (this.sea[name]!.value as Color).set(x).lerp(TINT.set(y), t).lerp(TINT.set(DAWN[name]), noon * 0.7);
    this.sunlight.position.copy(this.sea.sun!.value as Vector3).multiplyScalar(90);
    const join = this.risen > 0.5;
    const atSea = this.chapter < 1.5 || Math.abs(this.chapter - 3) < 0.5;
    this.sunlight.target.position.set(join ? OWN.x * 0.6 : -6, 0, join ? OWN.z * 0.6 : 0);
    if (atSea) this.sunlight.target.position.copy(this.shipAt);
    this.sunlight.position.add(this.sunlight.target.position).setY(Math.max(this.sunlight.position.y, 26));
    this.sunlight.intensity = mix(a.light, b.light) * (1 + noon * 2);
    this.sunlight.color.set("#a9cfe6").lerp(TINT.set("#ffd9a3"), 1 - (this.sea.night!.value as number));
    // By day there is little to glow, and on paper nothing.
    this.bloom.strength = (0.1 + 0.42 * (this.sea.night!.value as number)) * MathUtils.smoothstep(this.opening, 2.6, 5);
    this.skylight.intensity = 0.55 + (1 - (this.sea.night!.value as number)) * 0.9;
    const wet = (1 - Math.min(1, this.chapter * 1.4)) * 0.34;
    (this.rain.material as MeshBasicMaterial).opacity = wet;
    this.rain.visible = wet > 0.01 && !this.still;
    // Far lightning, seldom and soft.
    const since = (time + 6) % 13;
    this.sea.flash!.value = this.still || this.chapter > 0.8 ? 0 : Math.exp(-since * 3.2) * 0.8;

    // The lighthouse looks at the ship while it reads the message, and around otherwise.
    const reading = 1 - Math.min(1, Math.abs(this.chapter - 1) * 2.2);
    const towards = Math.atan2(this.shipAt.x - LIGHTHOUSE.x, this.shipAt.z - LIGHTHOUSE.z);
    const turning = (time * 0.42) % (Math.PI * 2);
    this.tower.beam.rotation.y = turning + shortest(turning, towards) * MathUtils.smoothstep(reading, 0, 0.8);
    this.tower.beam.rotation.x = 0.03 * reading;
    this.tower.strength.forEach((s, n) => (s.value = (n ? 0.3 : 0.85) * (0.35 + 0.65 * (this.sea.night!.value as number))));

    const view = this.view;
    const pulse = 0.72 + 0.28 * Math.sin(time * 3.1);
    const told = MathUtils.smoothstep(this.chapter, 1.35, 1.9); // before that nobody knows who waits
    const set = (n: number, color: Color, power: number) => {
      const lamp = this.lamps[n]!;
      lamp.color.lerp(color, 0.08);
      lamp.power += (power - lamp.power) * 0.08;
      lamp.light.color.copy(lamp.color);
      lamp.light.intensity = lamp.power * 26;
      (lamp.halo.material as MeshBasicMaterial).color.copy(lamp.color).multiplyScalar(lamp.power * 0.5);
      (this.sea.lamps!.value as Vector4[])[n]!.set(lamp.at.x, lamp.at.y, lamp.at.z, lamp.power);
      (this.sea.glows!.value as Color[])[n]!.copy(lamp.color);
      return lamp;
    };
    set(0, TINT.set("#ffedc0"), 1.5);
    (["hospital", "pumps", "works"] as const).forEach((name, n) => {
      const c = view?.customers?.[name];
      const now = this.day;
      const served = now >= 0 && c !== undefined && now >= c.complete;
      const waits = c !== undefined && (now >= 0 ? now > c.due && !served : c.complete > c.due) && told > 0.5 && this.chapter < 6.4;
      const lamp = set(n + 1, waits ? things.LATE : things.WARM, waits ? 1.25 * pulse : served ? 1.15 : now >= 0 ? 0.25 : 0.55);
      this.buildings[name].glass.color.copy(lamp.color).multiplyScalar(0.35 + lamp.power * 0.95);
    });
    const gone = view?.otherGone && this.chapter > 5.5;
    const delta = set(4, things.WARM, gone ? 0 : 0.6);
    this.buildings.delta.glass.color.copy(delta.color).multiplyScalar(0.02 + delta.power * 1.5);
    set(5, things.WARM, 0.35);
    this.lamps[6]!.at.set(this.shipAt.x, this.shipAt.y + 2.6, this.shipAt.z);
    this.lamps[6]!.light.position.copy(this.lamps[6]!.at);
    this.lamps[6]!.halo.position.copy(this.lamps[6]!.at);
    set(6, things.WARM, 0.3);
    set(7, things.WARM, this.risen * this.grown[0]! * 0.5);
    this.own.glass.color.copy(things.WARM).multiplyScalar(1.3);
    for (const { halo } of this.lamps) halo.quaternion.copy(this.camera.quaternion);

    for (const thread of this.threads.values()) {
      const goods = view?.goods.find((g) => keyOf(g) === thread.key);
      thread.arrived = this.day >= 0 && goods ? MathUtils.clamp((this.day - Math.max(0, goods.day - 2)) / Math.min(2, goods.day), 0, 1) : null;
      thread.group.visible = told > 0.2 && this.chapter < 6.75 && Math.abs(this.chapter - 3) > 0.45;
    }
    const show = (boxes: InstancedMesh, count: number) => (boxes.count = Math.min(count, boxes.instanceMatrix.count));
    show(this.stock, view?.boxes.stock ?? 0);
    show(this.far, view?.boxes.far ?? 0);
  }

  /** Words that belong to a place follow it. */
  private place() {
    for (const label of this.labels()) {
      const name = label.dataset.at!;
      const future = /^future(\d)$/.exec(name);
      if (future) P.copy(this.ghosts[Number(future[1])]!.group.position).setY(4.6);
      else if (name === "ship") P.copy(this.shipAt).setY(this.shipAt.y + 4.6);
      else if (name === "lighthouse") P.copy(LIGHTHOUSE).setY(LIGHTHOUSE.y + 1.6);
      else if (name.startsWith("own")) P.copy(OWN).add(PARTS[Number(name.slice(3))]!);
      else P.copy(SPOTS[name as Exclude<Spot, "ship">]).add(LIFT);
      P.project(this.camera);
      const [x, y] = [((P.x + 1) / 2) * this.size.width, ((1 - P.y) / 2) * this.size.height];
      const words = this.voyage && this.size.width <= 860 ? 0.44 : 1; // on a phone the lower part is for reading
      const seen = P.z < 1 && x > -40 && x < this.size.width + 40 && y > 0 && y < this.size.height * words;
      label.style.transform = `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px) translate(-50%, -100%)`;
      label.style.visibility = seen ? "visible" : "hidden";
    }
  }
}

const keyOf = (g: Goods) => [g.from, g.to, g.boxes, g.tone].join();
const shortest = (from: number, to: number) => Math.atan2(Math.sin(to - from), Math.cos(to - from));
/** Grows a little too far and settles. */
const back = (t: number) => 1 + 2.7 * (t - 1) ** 3 + 1.7 * (t - 1) ** 2;
const UP = new Vector3(0, 1, 0);
const FLAT = new Vector3(1, 0, 1);
/** Above the town hall, the pier, the warehouse, the lighthouse, the mast and the bridge. */
const PARTS = [v(2.1, 3, 1.9), v(-9.5, 2, -1), v(-1.9, 3.4, -0.9), v(3.3, 6.6, -3.4), v(-2.6, 4.6, 3.4), v(-9, 4.4, -9)];
const LIFT = new Vector3(0, 0.9, 0);
const ABOVE = new Vector3(-16, 120, 12);
const NORTH = new Vector3(0, 0, -1);
const [A, B, C, D, P] = [v(0, 0, 0), v(0, 0, 0), v(0, 0, 0), v(0, 0, 0), v(0, 0, 0)];
const TINT = new Color();
