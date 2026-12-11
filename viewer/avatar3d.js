// 3D avatar for the OpenSwing viewer. Reads out/<clip>/avatar3d.json (made by lab/fuse3d.py)
// and draws a toned grey body you can spin around. Units are inches:
// x to the target, y up, z to the ball.
import * as THREE from "./vendor/three.module.min.js";

const V = (a) => new THREE.Vector3(a[0], a[1], a[2]);
const Yax = new THREE.Vector3(0, 1, 0);
const store = {};          // path -> "loading" | "missing" | data
const fetchGen = {};       // path -> monotonic fetch generation for invalidation safety
let cur = null;            // data being shown
let curPath = null;        // path that cur was loaded from
let built = null;          // scene objects
let lastView = null, lastRow = -1;

// ---------- stage ----------
const stage = document.getElementById("stage");
const canvas = document.createElement("canvas");
canvas.id = "avatar3d";
canvas.style.cssText = "position:absolute;inset:0;width:100%;height:100%;display:none;touch-action:none;cursor:grab";
stage.insertBefore(canvas, document.getElementById("overlay").nextSibling);

const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, preserveDrawingBuffer: true });
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFSoftShadowMap;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.0;
const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(28, 1, 5, 3000);
const orbit = { az: 0, el: 0.1, dist: 230, target: new THREE.Vector3(0, 36, 0) };
const PRESET = {
  "face-on": { az: 0, el: 0.08 },                // camera on the ball side, looking at the chest
  "down-the-line": { az: -Math.PI / 2, el: 0.08 }, // camera behind the hands, looking at the target
};

function placeCamera() {
  const c = Math.cos(orbit.el), d = orbit.dist;
  camera.position.set(orbit.target.x + d * c * Math.sin(orbit.az), orbit.target.y + d * Math.sin(orbit.el), orbit.target.z + d * c * Math.cos(orbit.az));
  camera.lookAt(orbit.target);
}
function resize() {
  const w = canvas.clientWidth || stage.clientWidth, h = canvas.clientHeight || stage.clientHeight;
  if (!w || !h) return;
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.setSize(w, h, false);
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
}
function render() {
  if (canvas.style.display === "none") return;
  placeCamera();
  renderer.render(scene, camera);
}

// studio: a dark room that matches the rest of OpenSwing. The floor is a measuring grid in feet,
// with the target line in yellow, and it fades into the dark so the body is the only bright thing.
const BG = 0x0d0e0c;
let targetLine = null;
scene.background = new THREE.Color(BG);
scene.fog = new THREE.Fog(BG, 300, 640);
(function studio() {
  // floor, lit in a pool under the golfer
  const g = document.createElement("canvas"); g.width = g.height = 512;
  const c = g.getContext("2d"), gr = c.createRadialGradient(256, 256, 10, 256, 256, 256);
  gr.addColorStop(0, "#3a3f35"); gr.addColorStop(0.16, "#262a23"); gr.addColorStop(0.45, "#141612"); gr.addColorStop(1, "#141612");
  c.fillStyle = gr; c.fillRect(0, 0, 512, 512);
  const tex = new THREE.CanvasTexture(g); tex.colorSpace = THREE.SRGBColorSpace;
  const floor = new THREE.Mesh(new THREE.CircleGeometry(1100, 72), new THREE.MeshStandardMaterial({ map: tex, roughness: 1, metalness: 0 }));
  floor.rotation.x = -Math.PI / 2; floor.receiveShadow = true; scene.add(floor);
  // grid: a line every foot, a heavier one every yard
  const lines = (step, half, color, opacity, y) => {
    const pts = [];
    for (let v = -half; v <= half + 0.01; v += step) { pts.push(v, y, -half, v, y, half, -half, y, v, half, y, v); }
    const geo = new THREE.BufferGeometry(); geo.setAttribute("position", new THREE.Float32BufferAttribute(pts, 3));
    scene.add(new THREE.LineSegments(geo, new THREE.LineBasicMaterial({ color, transparent: true, opacity })));
  };
  lines(12, 432, 0xf2f0e8, 0.07, 0.04);
  lines(36, 432, 0xf2f0e8, 0.13, 0.05);
  // target line through the ball, and the line the feet stand on
  const strip = (x0, z0, x1, z1, wd, color, opacity) => {
    const len = Math.hypot(x1 - x0, z1 - z0);
    const m = new THREE.Mesh(new THREE.PlaneGeometry(len, wd), new THREE.MeshBasicMaterial({ color, transparent: true, opacity, fog: true }));
    m.rotation.x = -Math.PI / 2; m.rotation.z = -Math.atan2(z1 - z0, x1 - x0);
    m.position.set((x0 + x1) / 2, 0.08, (z0 + z1) / 2); scene.add(m);
    return m;
  };
  targetLine = strip(-400, 0, 400, 0, 0.7, 0xf5c518, 0.85);
  targetLine.visible = false;                                 // placed once the ball position is known
  scene.add(new THREE.HemisphereLight(0xdfe6f2, 0x1c1f19, 0.85));
  const key = new THREE.DirectionalLight(0xffffff, 2.5);
  key.position.set(-70, 170, 150); key.castShadow = true;
  key.shadow.mapSize.set(2048, 2048);
  Object.assign(key.shadow.camera, { left: -70, right: 70, top: 90, bottom: -20, near: 10, far: 500 });
  key.shadow.bias = -0.0005; key.shadow.radius = 6;
  scene.add(key);
  const rim = new THREE.DirectionalLight(0xf5c518, 1.5); rim.position.set(120, 90, -140); scene.add(rim);   // yellow edge light from behind
  const rim2 = new THREE.DirectionalLight(0x6fc3ff, 0.9); rim2.position.set(-140, 60, -100); scene.add(rim2);
  const fill = new THREE.DirectionalLight(0xffffff, 0.55); fill.position.set(60, 40, 160); scene.add(fill);
})();

// ---------- body ----------
const SKIN = new THREE.MeshStandardMaterial({ color: 0xa9adb5, roughness: 0.46, metalness: 0.22 });
const GLOVE = new THREE.MeshStandardMaterial({ color: 0xf6f6f4, roughness: 0.55 });
const SHOE = new THREE.MeshStandardMaterial({ color: 0x4a4d54, roughness: 0.6, metalness: 0.1 });
const DOT = new THREE.MeshBasicMaterial({ color: 0xf5c518, fog: false });

const G = (x, m, s) => Math.exp(-((x - m) * (x - m)) / (2 * s * s));
const dAng = (a, m) => ((a - m + 540) % 360) - 180;   // degrees between two directions

// A limb with muscle shape: radius changes along its length (prof = [[t 0..1, radius]]),
// and bumps = [height, around (0 = front), spread around, t along, spread along] add single muscles.
function muscle(prof, len, k, bumps) {
  const curve = new THREE.SplineCurve(prof.map(([t, r]) => new THREE.Vector2(r * k, t * len)));
  const pts = [new THREE.Vector2(0, -prof[0][1] * k * 0.5)];
  for (const p of curve.getPoints(36)) pts.push(new THREE.Vector2(Math.max(p.x, 0.01), p.y));
  pts.push(new THREE.Vector2(0, len + prof[prof.length - 1][1] * k * 0.5));
  const geo = new THREE.LatheGeometry(pts, 40);
  if (bumps) {
    const p = geo.attributes.position;
    for (let i = 0; i < p.count; i++) {
      const x = p.getX(i), z = p.getZ(i), r = Math.hypot(x, z);
      if (r < 0.3 * k) continue;
      const a = (Math.atan2(x, z) * 180) / Math.PI, t = p.getY(i) / len;
      let m = 0;
      for (const [h, a0, sa, t0, st] of bumps) m += h * G(dAng(a, a0), 0, sa) * G(t, t0, st);
      const f = (r + m * k) / r;
      p.setX(i, x * f); p.setZ(i, z * f);
    }
    geo.computeVertexNormals();
  }
  const m = new THREE.Mesh(geo, SKIN);
  m.castShadow = true;
  return m;
}
const ball = (r, mat) => { const m = new THREE.Mesh(new THREE.SphereGeometry(r, 24, 18), mat || SKIN); m.castShadow = true; return m; };

const PROF = {
  upperArm: [[0, 2.4], [0.14, 2.6], [0.3, 2.15], [0.5, 2.1], [0.66, 1.95], [0.86, 1.75], [1, 1.7]],
  foreArm: [[0, 1.7], [0.16, 2.1], [0.38, 1.9], [0.7, 1.45], [0.9, 1.2], [1, 1.15]],
  thigh: [[0, 3.4], [0.16, 3.55], [0.4, 3.2], [0.68, 2.65], [0.9, 2.25], [1, 2.2]],
  calf: [[0, 2.15], [0.1, 2.0], [0.28, 2.2], [0.46, 2.05], [0.72, 1.55], [0.92, 1.35], [1, 1.4]],
  neck: [[0, 2.5], [0.4, 2.15], [1, 2.1]],
};
const BUMPS = {
  upperArm: [[0.55, 0, 38, 0.5, 0.15], [0.5, 180, 45, 0.38, 0.17], [0.35, 90, 40, 0.12, 0.1], [0.35, -90, 40, 0.12, 0.1]],   // biceps, triceps, deltoid
  foreArm: [[0.35, 0, 50, 0.2, 0.12], [0.25, 180, 50, 0.22, 0.12]],
  thigh: [[0.6, 0, 42, 0.36, 0.2], [0.4, 180, 45, 0.4, 0.2], [0.35, -35, 22, 0.84, 0.07], [0.3, 40, 22, 0.8, 0.07]],          // quads, hamstrings, above the knee
  calf: [[0.75, 180, 42, 0.26, 0.12], [0.3, 180, 30, 0.42, 0.1], [-0.12, 0, 40, 0.5, 0.25]],                                  // calf, flat shin
};
// torso slices from crotch up to the neck base: [u along spine, half width, half depth, forward shift]
const TORSO = [
  [-0.2, 0.6, 0.6, 0], [-0.14, 3.4, 2.8, 0], [-0.05, 5.7, 3.7, -0.2], [0.05, 6.1, 3.9, -0.2], [0.2, 5.9, 3.8, -0.1],
  [0.36, 5.7, 3.7, 0.1], [0.5, 6.1, 4.0, 0.3], [0.64, 7.0, 4.4, 0.4], [0.78, 7.9, 4.6, 0.4], [0.9, 8.1, 4.3, 0.2],
  [0.98, 6.6, 3.5, -0.1], [1.05, 3.3, 2.8, -0.2], [1.1, 0.6, 0.6, -0.2],
];
const SEG = 72, NR = 56;
// muscles on the trunk, in inches out from the skin. a: 90 = front, 270 = back.
function sculpt(u, a) {
  let m = 0;
  for (const s of [-1, 1]) {
    m += 0.85 * G(dAng(a, 90 + s * 34), 0, 20) * G(u, 0.81, 0.07);                                   // chest
    for (const uu of [0.26, 0.37, 0.48, 0.59]) m += 0.34 * G(dAng(a, 90 + s * 13), 0, 8.5) * G(u, uu, 0.036); // abs
    m += 0.35 * G(dAng(a, 90 + s * 60), 0, 15) * G(u, 0.33, 0.1);                                     // obliques
    m += 0.25 * G(dAng(a, 90 + s * 62), 0, 12) * G(u, 0.56, 0.06);                                    // ribs
    m += 0.8 * G(dAng(a, 270 + s * 50), 0, 22) * G(u, 0.62, 0.14);                                    // lats
    m += 0.6 * G(dAng(a, 270 + s * 26), 0, 16) * G(u, 0.86, 0.07);                                    // shoulder blades
    m += 0.5 * G(dAng(a, 270 + s * 30), 0, 22) * G(u, 0.99, 0.04);                                    // traps
    m += 0.35 * G(dAng(a, 270 + s * 14), 0, 8) * G(u, 0.3, 0.14);                                     // low back
    m += 1.3 * G(dAng(a, 270 + s * 36), 0, 26) * G(u, -0.01, 0.1);                                    // seat
  }
  m -= 0.45 * G(dAng(a, 90), 0, 5) * G(u, 0.82, 0.08);     // line between the chest muscles
  m -= 0.3 * G(dAng(a, 90), 0, 3.5) * G(u, 0.42, 0.16);    // line down the abs
  m -= 0.3 * G(dAng(a, 90), 0, 30) * G(u, 0.7, 0.025);     // under the chest
  m -= 0.55 * G(dAng(a, 270), 0, 6) * G(u, 0.5, 0.28);     // spine
  return m;
}
const RING = [];
for (let r = 0; r < NR; r++) {
  const u = -0.2 + (1.3 * r) / (NR - 1);
  let j = 0; while (j < TORSO.length - 2 && TORSO[j + 1][0] < u) j++;
  const A = TORSO[j], B = TORSO[j + 1], t = Math.min(1, Math.max(0, (u - A[0]) / (B[0] - A[0])));
  const w = A[1] + (B[1] - A[1]) * t, d = A[2] + (B[2] - A[2]) * t, fz = A[3] + (B[3] - A[3]) * t;
  const pts = [];
  for (let s = 0; s < SEG; s++) {
    const a = (s / SEG) * Math.PI * 2, ca = Math.cos(a), sa = Math.sin(a);
    // squarer than an ellipse, so the back is flat and the sides are full
    const fade = Math.min(1, w / 5);
    const m = sculpt(u, (s / SEG) * 360) * fade;
    pts.push([Math.sign(ca) * Math.pow(Math.abs(ca), 0.8) * w + m * ca, Math.sign(sa) * Math.pow(Math.abs(sa), 0.8) * d + fz + m * sa]);
  }
  RING.push({ u, pts });
}

const STEEL = new THREE.MeshStandardMaterial({ color: 0xd5d7dc, roughness: 0.25, metalness: 0.85 });
const GRIP = new THREE.MeshStandardMaterial({ color: 0x2a2b2f, roughness: 0.85 });
const GHOST = new THREE.MeshStandardMaterial({ color: 0x6fc3ff, roughness: 0.5, transparent: true, opacity: 0.38, depthWrite: false });
const SHARED_MATS = new Set([SKIN, GLOVE, SHOE, DOT, STEEL, GRIP, GHOST]);

// Dispose geometries (and any non-shared materials) inside a group to avoid GPU memory leaks.
function disposeGroup(group) {
  if (!group) return;
  group.traverse((obj) => {
    if (obj.geometry && typeof obj.geometry.dispose === "function") obj.geometry.dispose();
    if (obj.material) {
      const mats = Array.isArray(obj.material) ? obj.material : [obj.material];
      for (const m of mats) {
        if (m && !SHARED_MATS.has(m) && typeof m.dispose === "function") m.dispose();
      }
    }
  });
}

function build(data) {
  const g = new THREE.Group();
  const n = {}; data.names.forEach((s, i) => (n[s] = i));
  const k = (data.height_in || 70) / 70;
  const f0 = data.frames[0], len = (a, b) => V(f0[n[a]]).distanceTo(V(f0[n[b]]));
  const o = { g, n, k, limbs: [], balls: [], dots: [], lead: data.handed === "left" ? "r_" : "l_" };
  const limb = (a, b, prof) => { const m = muscle(PROF[prof], len(a, b), k, BUMPS[prof]); g.add(m); o.limbs.push([m, a, b, prof]); };
  for (const s of ["l_", "r_"]) {
    limb(s + "shoulder", s + "elbow", "upperArm");
    limb(s + "elbow", s + "wrist", "foreArm");
    limb(s + "hip", s + "knee", "thigh");
    limb(s + "knee", s + "ankle", "calf");
    for (const [j, r] of [["shoulder", 2.75], ["elbow", 1.7], ["knee", 2.2], ["ankle", 1.45]]) { const b = ball(r * k); g.add(b); o.balls.push([b, s + j]); }
    const cuff = ball(1.25 * k, GLOVE); g.add(cuff); o.balls.push([cuff, s + "wrist"]);
  }
  // torso skin, reshaped every frame
  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.BufferAttribute(new Float32Array(NR * SEG * 3), 3));
  const idx = [];
  for (let r = 0; r < NR - 1; r++) for (let s = 0; s < SEG; s++) {
    const a = r * SEG + s, b = r * SEG + ((s + 1) % SEG), c = a + SEG, d = b + SEG;
    idx.push(a, c, b, b, c, d);
  }
  geo.setIndex(idx);
  o.torso = new THREE.Mesh(geo, SKIN); o.torso.castShadow = true; o.torso.frustumCulled = false; g.add(o.torso);
  // head, neck, cap
  o.neck = muscle(PROF.neck, 1, k); g.add(o.neck);
  o.head = new THREE.Group(); g.add(o.head);
  const skull = ball(1); o.head.add(skull); o.skull = skull;
  const jaw = ball(1); o.head.add(jaw); o.jaw = jaw;
  const cap = new THREE.Mesh(new THREE.SphereGeometry(1, 28, 14, 0, Math.PI * 2, 0, Math.PI / 2), SKIN); cap.castShadow = true; o.head.add(cap); o.cap = cap;
  const brim = new THREE.Mesh(new THREE.CylinderGeometry(1, 1, 0.08, 28, 1, false, -Math.PI / 2, Math.PI), SKIN); brim.castShadow = true; o.head.add(brim); o.brim = brim;
  // gloved hands: fingers wrapped round the grip, back of the hand toward the wrist
  o.hands = []; o.shoes = [];
  for (const s of ["l_", "r_"]) {
    const h = new THREE.Group();
    for (let i = 0; i < 4; i++) {
      const fng = new THREE.Mesh(new THREE.TorusGeometry(0.74 * k, 0.37 * k, 10, 20), GLOVE);
      fng.rotation.y = Math.PI / 2; fng.position.x = (i - 1.5) * 0.74 * k; fng.castShadow = true; h.add(fng);
    }
    const back = ball(1, GLOVE); back.scale.set(1.75 * k, 0.8 * k, 1.25 * k); back.position.y = 0.75 * k; h.add(back);
    const thumb = ball(1, GLOVE); thumb.scale.set(1.2 * k, 0.42 * k, 0.45 * k); thumb.position.set(0.5 * k, -0.2 * k, 1.05 * k); h.add(thumb);
    g.add(h); o.hands.push([h, s]);
    const sh = ball(1, SHOE); g.add(sh); o.shoes.push([sh, s]);
  }
  // club
  if (data.club) {
    const L = data.club.length_in * k, c = new THREE.Group();
    const shaft = new THREE.Mesh(new THREE.CylinderGeometry(0.17 * k, 0.24 * k, L, 12), STEEL); shaft.position.y = L / 2; shaft.castShadow = true; c.add(shaft);
    const grip = new THREE.Mesh(new THREE.CylinderGeometry(0.4 * k, 0.5 * k, 10.5 * k, 14), GRIP); grip.position.y = 5.25 * k; c.add(grip);
    let head;
    if (data.club.length_in >= 42) { head = ball(1, GRIP); head.scale.set(2.3 * k, 1.5 * k, 2.2 * k); head.position.set(0, L, 1.6 * k); }
    else { head = new THREE.Mesh(new THREE.BoxGeometry(0.75 * k, 2.3 * k, 3.6 * k), STEEL); head.position.set(0, L - 0.5 * k, 1.6 * k); head.rotation.x = -0.45; head.castShadow = true; }
    c.add(head); g.add(c); o.club = c; o.clubLen = L;
  }
  // tracking markers
  for (const j of ["l_shoulder", "r_shoulder", "l_elbow", "r_elbow", "l_wrist", "r_wrist", "l_hip", "r_hip", "l_knee", "r_knee", "l_ankle", "r_ankle"]) {
    const d = new THREE.Mesh(new THREE.SphereGeometry(0.42 * k, 10, 8), DOT); g.add(d); o.dots.push([d, j]);
  }
  return o;
}

const tA = new THREE.Vector3(), tB = new THREE.Vector3(), tC = new THREE.Vector3();
const _aimX = new THREE.Vector3(), _aimZ = new THREE.Vector3();
const _hipL = new THREE.Vector3(), _hipR = new THREE.Vector3(), _shL = new THREE.Vector3(), _shR = new THREE.Vector3();
const _pelvis = new THREE.Vector3(), _neck = new THREE.Vector3(), _spine = new THREE.Vector3(), _U = new THREE.Vector3();
const _Lh = new THREE.Vector3(), _Ls = new THREE.Vector3();
const _fc = new THREE.Vector3(), _fL = new THREE.Vector3(), _fF = new THREE.Vector3();
const _hipF = new THREE.Vector3(), _chestF = new THREE.Vector3();
const _v1 = new THREE.Vector3(), _v2 = new THREE.Vector3(), _v3 = new THREE.Vector3(), _v4 = new THREE.Vector3();
const _top = new THREE.Vector3(), _up = new THREE.Vector3(), _headC = new THREE.Vector3(), _fwd = new THREE.Vector3(), _left = new THREE.Vector3();
const _reachL = new THREE.Vector3(), _reachR = new THREE.Vector3(), _mid = new THREE.Vector3(), _cd = new THREE.Vector3();
const _at = new THREE.Vector3(), _toW = new THREE.Vector3(), _handY = new THREE.Vector3(), _handZ = new THREE.Vector3();
const _heel = new THREE.Vector3(), _toe = new THREE.Vector3(), _shoeD = new THREE.Vector3();
const basis = new THREE.Matrix4();

function setP(dst, fr, idx) {
  const a = fr[idx];
  return dst.set(a[0], a[1], a[2]);
}

// turn a part so its length runs along dir and its front faces ref as nearly as it can
function aim(obj, dir, ref) {
  _aimZ.copy(ref).addScaledVector(dir, -ref.dot(dir));
  if (_aimZ.lengthSq() < 1e-4) { _aimZ.set(0, 0, 1).addScaledVector(dir, -dir.z); if (_aimZ.lengthSq() < 1e-4) _aimZ.set(1, 0, 0); }
  _aimZ.normalize();
  _aimX.crossVectors(dir, _aimZ);
  basis.makeBasis(_aimX, dir, _aimZ); obj.quaternion.setFromRotationMatrix(basis);
}
function pose(o, fr, clubDir) {
  const k = o.k, n = o.n;
  // torso frame: U up the spine, L to the golfer's left, F out of the chest
  setP(_hipL, fr, n.l_hip); setP(_hipR, fr, n.r_hip);
  setP(_shL, fr, n.l_shoulder); setP(_shR, fr, n.r_shoulder);
  _pelvis.addVectors(_hipL, _hipR).multiplyScalar(0.5);
  setP(_neck, fr, n.neck);
  _spine.subVectors(_neck, _pelvis);
  _U.copy(_spine).normalize();
  const side = (v) => v.addScaledVector(_U, -v.dot(_U)).normalize();
  side(_Lh.subVectors(_hipL, _hipR));
  side(_Ls.subVectors(_shL, _shR));
  const evalFrame = (u) => {
    const t = Math.min(1, Math.max(0, u)), w = t * t * (3 - 2 * t);
    _fL.copy(_Lh).lerp(_Ls, w);
    side(_fL);
    _fc.copy(_pelvis).addScaledVector(_spine, u);
    _fF.crossVectors(_fL, _U);
  };
  evalFrame(0); _hipF.copy(_fF);
  evalFrame(1); _chestF.copy(_fF);
  for (const [m, a, b, prof] of o.limbs) {
    setP(_v1, fr, n[a]); setP(_v2, fr, n[b]);
    _v3.subVectors(_v2, _v1).normalize();
    m.position.copy(_v1);
    let ref = _hipF;                                       // legs: kneecap faces where the hips face
    if (prof === "upperArm") {                             // biceps sits inside the bend of the elbow
      setP(_v4, fr, n[a.slice(0, 2) + "wrist"]).sub(_v2).normalize();
      _v4.addScaledVector(_v3, -_v4.dot(_v3)).multiplyScalar(1.5).add(_chestF);
      ref = _v4;
    } else if (prof === "foreArm") ref = _chestF;
    aim(m, _v3, ref);
  }
  for (const [b, j] of o.balls) b.position.copy(setP(_v1, fr, n[j]));
  const pos = o.torso.geometry.attributes.position;
  for (let r = 0; r < NR; r++) {
    const ring = RING[r], pts = ring.pts, base = r * SEG;
    evalFrame(ring.u);
    for (let s = 0; s < SEG; s++) {
      tA.copy(_fc).addScaledVector(_fL, pts[s][0] * k).addScaledVector(_fF, pts[s][1] * k);
      pos.setXYZ(base + s, tA.x, tA.y, tA.z);
    }
  }
  pos.needsUpdate = true; o.torso.geometry.computeVertexNormals();
  // head
  setP(_top, fr, n.head);
  const hd = _top.distanceTo(_neck);
  _up.subVectors(_top, _neck).normalize();
  const rx = hd * 0.27, ry = hd * 0.34, rz = hd * 0.31;
  _headC.copy(_top).addScaledVector(_up, -ry);
  setP(_fwd, fr, n.nose).sub(_headC); _fwd.addScaledVector(_up, -_fwd.dot(_up));
  if (_fwd.length() < 0.5) _fwd.copy(_chestF);
  _fwd.normalize();
  _left.crossVectors(_up, _fwd).normalize();
  basis.makeBasis(_left, _up, _fwd); o.head.quaternion.setFromRotationMatrix(basis); o.head.position.copy(_headC);
  o.skull.scale.set(rx, ry, rz);
  o.jaw.scale.set(rx * 0.78, ry * 0.7, rz * 0.8); o.jaw.position.set(0, -ry * 0.45, rz * 0.2);
  o.cap.scale.set(rx * 1.07, ry * 1.07, rz * 1.07); o.cap.position.set(0, ry * 0.1, 0);
  o.brim.scale.set(rx * 0.9, 1, rz * 0.95); o.brim.position.set(0, ry * 0.2, rz * 0.85); o.brim.rotation.x = 0.12;
  o.neck.position.copy(_neck).addScaledVector(_up, -hd * 0.08);
  o.neck.quaternion.setFromUnitVectors(Yax, _up); o.neck.scale.set(1, hd * 0.55, 1);
  // grip: both hands sit on the club, lead hand nearer the butt end
  setP(_v1, fr, n.l_wrist); setP(_v2, fr, n.l_elbow);
  _reachL.copy(_v1).add(_v3.subVectors(_v1, _v2).normalize().multiplyScalar(1.9 * k));
  setP(_v1, fr, n.r_wrist); setP(_v2, fr, n.r_elbow);
  _reachR.copy(_v1).add(_v3.subVectors(_v1, _v2).normalize().multiplyScalar(1.9 * k));
  _mid.addVectors(_reachL, _reachR).multiplyScalar(0.5);
  if (clubDir) {
    _cd.set(clubDir[0], clubDir[1], clubDir[2]).normalize();
  } else {
    _cd.subVectors(_mid, _pelvis).cross(Yax);
    if (_cd.lengthSq() < 1e-4) _cd.set(1, 0, 0);
    _cd.normalize();
  }
  for (const [h, s] of o.hands) {
    _at.copy(_mid).addScaledVector(_cd, (s === o.lead ? -1.6 : 1.6) * k);
    setP(_toW, fr, n[s + "wrist"]).sub(_at);
    h.position.copy(_at);
    _handY.copy(_toW).addScaledVector(_cd, -_toW.dot(_cd));
    if (_handY.lengthSq() < 1e-4) _handY.copy(Yax);
    _handY.normalize();
    _handZ.crossVectors(_cd, _handY);
    basis.makeBasis(_cd, _handY, _handZ); h.quaternion.setFromRotationMatrix(basis);
  }
  if (o.club) {
    o.club.position.copy(_mid).addScaledVector(_cd, -4.2 * k);
    _v1.subVectors(_mid, _pelvis);
    aim(o.club, _cd, _v1);
    // the flat cameras can leave the hands a little low: never push the head through the ground
    const drop = -_cd.y * o.clubLen;
    o.club.scale.y = drop > 1 ? Math.max(0.7, Math.min(1, (o.club.position.y - 1.2 * k) / drop)) : 1;
  }
  // shoes from heel to toe, soles on the ground
  for (const [sh, s] of o.shoes) {
    setP(_heel, fr, n[s + "heel"]); setP(_toe, fr, n[s + "big_toe"]);
    _shoeD.subVectors(_toe, _heel); _shoeD.y *= 0.5;
    const L = Math.min(11 * k, Math.max(_shoeD.length(), 8 * k)); _shoeD.normalize();
    tB.crossVectors(Yax, _shoeD).normalize(); tC.crossVectors(_shoeD, tB).normalize();
    basis.makeBasis(tB, tC, _shoeD); sh.quaternion.setFromRotationMatrix(basis);
    sh.scale.set(2.1 * k, 1.8 * k, L * 0.5 + 0.8 * k);
    sh.position.copy(_heel).addScaledVector(_shoeD, L * 0.45).setY(Math.max(1.7 * k, Math.min(_heel.y, _toe.y) + 1.7 * k));
  }
  for (const [d, j] of o.dots) {
    // sit the marker on the skin facing the camera, like stick-on tracking dots
    setP(_v1, fr, n[j]); tA.copy(camera.position); if (scene.scale.x < 0) tA.x = -tA.x;   // camera in the (maybe flipped) body's own frame
    tA.sub(_v1).normalize();
    d.position.copy(_v1).addScaledVector(tA, (j.includes("hip") ? 4.4 : j.includes("shoulder") ? 2.7 : j.includes("knee") ? 2.3 : 1.7) * k);
  }
}

// ---------- hand path ----------
// A string of small beads where the hands have been: blue going back, red coming down, pale after the hit.
const TRAIL = { mesh: null, n: 0, key: "" };
const C_BACK = new THREE.Color(0x4fb3ff), C_DOWN = new THREE.Color(0xff6b5e), C_THRU = new THREE.Color(0xc9c7bd);
function buildTrail(data) {
  if (TRAIL.mesh) {
    scene.remove(TRAIL.mesh);
    if (TRAIL.mesh.geometry) TRAIL.mesh.geometry.dispose();
    if (TRAIL.mesh.material) TRAIL.mesh.material.dispose();
    TRAIL.mesh = null;
  }
  const n = data.frames.length, k = (data.height_in || 70) / 70;
  const mesh = new THREE.InstancedMesh(new THREE.SphereGeometry(0.42 * k, 8, 6), new THREE.MeshBasicMaterial({ color: 0xffffff }), n);
  const li = data.names.indexOf("l_wrist"), ri = data.names.indexOf("r_wrist"), m4 = new THREE.Matrix4();
  for (let i = 0; i < n; i++) {
    const a = data.frames[i][li], b = data.frames[i][ri];
    m4.makeTranslation((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2);
    mesh.setMatrixAt(i, m4); mesh.setColorAt(i, C_BACK);
  }
  mesh.count = 0; mesh.frustumCulled = false;
  TRAIL.mesh = mesh; TRAIL.n = n; TRAIL.key = "";
  scene.add(mesh);
}
// rows are in swing order, so the beads from P1 to now are one run of instances
function setTrail(rowNow, o) {
  const mesh = TRAIL.mesh; if (!mesh || !cur) return;
  const rows = cur.rows[lastView] || cur.rows["face-on"];
  const rowOf = (f) => (f == null ? null : rows[Math.min(rows.length - 1, Math.max(0, f))]);
  const r1 = rowOf(o && o.p1), r4 = rowOf(o && o.p4), r7 = rowOf(o && o.p7);
  // target line: through the clubhead at address, which is where the ball sits
  if (targetLine && r1 != null && cur.club && cur.club.dir[r1]) {
    const li = cur.names.indexOf("l_wrist"), ri = cur.names.indexOf("r_wrist"), a = cur.frames[r1][li], b = cur.frames[r1][ri], d = cur.club.dir[r1];
    const kk = (cur.height_in || 70) / 70, len = Math.hypot(d[0], d[1], d[2]) || 1;
    targetLine.position.z = (a[2] + b[2]) / 2 + (d[2] / len) * (cur.club.length_in * kk - 4.2 * kk);
    targetLine.visible = true;
  } else if (targetLine) targetLine.visible = false;
  if (!o || !o.trail || r1 == null || rowNow <= r1) { mesh.count = 0; return; }
  const key = [r1, r4, r7].join(",");
  if (key !== TRAIL.key) {
    // put the beads from P1 first, in order, coloured by which part of the swing they belong to
    const li = cur.names.indexOf("l_wrist"), ri = cur.names.indexOf("r_wrist"), m4 = new THREE.Matrix4();
    for (let i = r1, j = 0; i < TRAIL.n; i++, j++) {
      const a = cur.frames[i][li], b = cur.frames[i][ri];
      m4.makeTranslation((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2);
      mesh.setMatrixAt(j, m4);
      mesh.setColorAt(j, r4 != null && i <= r4 ? C_BACK : r7 != null && i > r7 ? C_THRU : C_DOWN);
    }
    mesh.instanceMatrix.needsUpdate = true; if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
    TRAIL.key = key;
  }
  mesh.count = Math.max(0, Math.min(TRAIL.n - r1, rowNow - r1 + 1));
}

// ---------- camera buttons ----------
const VIEWS = [["Face on", 0, 0.08], ["Down the line", -Math.PI / 2, 0.08], ["Behind", Math.PI, 0.08], ["From above", 0, 1.45]];
const viewBar = document.createElement("div");
viewBar.className = "av-views";
viewBar.hidden = true;
// one dropdown for the camera, instead of a button for each view
const viewPick = document.createElement("select");
viewPick.className = "av-pick"; viewPick.title = "Camera angle for the 3D avatar";
// all the angles; a swing filmed from one side only gets just that side, because its depth is a guess
function fillPick(only) {
  viewPick.textContent = "";
  VIEWS.forEach(([name], i) => {
    if (only && !(only === "face-on" ? i === 0 : i === 1)) return;
    const o = document.createElement("option"); o.value = String(i); o.textContent = name; viewPick.appendChild(o);
  });
  viewPick.disabled = !!only;
  viewPick.title = only ? "Filmed from one side only, so the 3D body is shown from that side only" : "Camera angle for the 3D avatar";
  oneNote.hidden = !only;
}
const oneNote = document.createElement("span");
oneNote.className = "av-one"; oneNote.textContent = "One video · depth estimated"; oneNote.hidden = true;
oneNote.title = "Only one video for this swing. The body is real from this angle; how far each part is toward or away from the camera is a guess, so it cannot be spun";
fillPick(null);
viewPick.addEventListener("change", () => { const [, az, elv] = VIEWS[+viewPick.value]; glide(az * side(), elv); viewPick.blur(); });
for (const ev of ["pointerdown", "keydown"]) viewPick.addEventListener(ev, (e) => e.stopPropagation());
viewBar.appendChild(oneNote);
viewBar.appendChild(viewPick);
const roryBtn = document.createElement("button");
roryBtn.className = "tg rory3d"; roryBtn.id = "btnRory3d"; roryBtn.textContent = "Overlay comparison"; roryBtn.hidden = true;
roryBtn.title = "Draw comparison swing see-through on top, the same height, matched P position to P position, turned to the same hand (R)";
roryBtn.addEventListener("pointerdown", (e) => e.stopPropagation());
roryBtn.addEventListener("click", (e) => { e.stopPropagation(); const M = window.MotionLab; if (M) { M.state.ghost = !M.state.ghost; M.render(); } });
viewBar.appendChild(roryBtn);
const hint = document.createElement("span"); hint.className = "av-hint"; hint.textContent = "Drag to spin · scroll to zoom";
viewBar.appendChild(hint);
stage.appendChild(viewBar);
let gliding = null;
// swing the camera round to a preset instead of jumping there
function glide(az, elv) {
  cancelAnimationFrame(gliding);
  let from = orbit.az % (Math.PI * 2); if (from - az > Math.PI) from -= Math.PI * 2; if (az - from > Math.PI) from += Math.PI * 2;
  const el0 = orbit.el, t0 = performance.now();
  const stepFn = (now) => {
    const t = Math.min(1, (now - t0) / 450), e = t * t * (3 - 2 * t);
    orbit.az = from + (az - from) * e; orbit.el = el0 + (elv - el0) * e;
    refresh();
    if (t < 1) gliding = requestAnimationFrame(stepFn);
  };
  gliding = requestAnimationFrame(stepFn);
}

// ---------- mouse ----------
let drag = null;
canvas.addEventListener("pointerdown", (e) => { if (cur && cur.single) { e.stopPropagation(); return; } drag = { x: e.clientX, y: e.clientY, az: orbit.az, el: orbit.el }; canvas.setPointerCapture(e.pointerId); canvas.style.cursor = "grabbing"; e.stopPropagation(); });
canvas.addEventListener("pointermove", (e) => {
  if (!drag) return;
  orbit.az = drag.az - (e.clientX - drag.x) * 0.008;
  orbit.el = Math.min(1.45, Math.max(-0.05, drag.el + (e.clientY - drag.y) * 0.006));
  refresh();
});
const endDrag = () => { drag = null; canvas.style.cursor = cur && cur.single ? "default" : "grab"; };
canvas.addEventListener("pointerup", endDrag); canvas.addEventListener("pointercancel", endDrag);
canvas.addEventListener("wheel", (e) => {
  e.preventDefault(); e.stopPropagation();
  orbit.dist = Math.min(600, Math.max(50, orbit.dist * Math.exp(e.deltaY * (e.ctrlKey ? 0.01 : 0.0015))));
  refresh();
}, { passive: false });
canvas.addEventListener("dblclick", (e) => { e.stopPropagation(); snap(lastView); refresh(); });
function snap(view) { if (cur && cur.single) view = cur.single; viewPick.value = view === "down-the-line" ? "1" : "0"; const p = PRESET[view] || PRESET["face-on"]; orbit.az = p.az * side(); orbit.el = p.el; orbit.dist = 230; }
// -1 when the scene is drawn flipped. The camera presets swap sides with it, so "Down the line"
// stays behind the golfer, looking at the target.
function side() { return scene.scale.x < 0 ? -1 : 1; }
// The 3D file is built with the target on the golfer's left (x to the target, z to the ball),
// so a left-handed swing comes out as its mirror image, a right-handed one. Flip it back for a
// left-hander. The Mirror button flips it again, so a lefty can still be seen as a righty.
let mirrorOn = false;
function applyFlip() {
  const x = ((cur && cur.handed === "left") !== mirrorOn) ? -1 : 1;
  if (scene.scale.x !== x) { scene.scale.x = x; orbit.az = -orbit.az; refresh(); }
}
function refresh() { if (cur && built && lastRow >= 0) pose(built, cur.frames[lastRow], cur.club ? cur.club.dir[lastRow] : null); render(); }
if ("ResizeObserver" in window) new ResizeObserver(() => { resize(); render(); }).observe(stage);

// ---------- a second golfer drawn see-through on top, for comparing in 3D ----------
const ghost = { path: null, data: null, o: null };
// +1 when the body's front (left shoulder x up) faces +z, -1 when the points are a mirror image of that
function chirality(d, row) {
  const fr = d.frames[row || 0];
  setP(_v1, fr, d.names.indexOf("l_shoulder")).sub(setP(_v2, fr, d.names.indexOf("r_shoulder")));
  setP(_v3, fr, d.names.indexOf("l_hip")).sub(setP(_v4, fr, d.names.indexOf("r_hip")));
  _v1.add(_v3).cross(Yax);
  return _v1.z >= 0 ? 1 : -1;
}
function setGhost(path, row, o) {
  if (!path) { if (ghost.o) ghost.o.g.visible = false; return false; }
  const d = store[path];
  if (!d) { window.Avatar3D.want(path, true); return false; }
  if (d === "loading" || d === "missing") return false;
  if (ghost.path !== path) {
    if (ghost.o) { scene.remove(ghost.o.g); disposeGroup(ghost.o.g); ghost.o = null; }
    const g = build(d);
    g.g.traverse((m) => { if (m.isMesh) { m.material = GHOST; m.castShadow = false; } });
    for (const [dot] of g.dots) dot.visible = false;
    g.dots = []; g.g.renderOrder = 2;
    ghost.path = path; ghost.data = d; ghost.o = g; scene.add(g.g);
  }
  const g = ghost.o, data = ghost.data;
  const r = Math.min(data.frames.length - 1, Math.max(0, Math.round(row)));
  pose(g, data.frames[r], data.club ? data.club.dir[r] : null);
  // same size as the open golfer, and turned to the same hand if one is a mirror image of the other
  const sc = (cur && cur.height_in || 70) / (data.height_in || 70);
  const flip = cur && chirality(cur, o && o.curRow0) !== chirality(data, o && o.ghostRow0) ? -1 : 1;
  g.g.scale.set(flip * sc, sc, sc);
  g.g.visible = true;
  return flip < 0;
}

// ---------- what the viewer calls ----------
window.Avatar3D = {
  // true once the 3D file for this swing is loaded; starts loading it the first time it is asked for
  want(path, justLoad) {
    const s = store[path];
    if (justLoad && s) return s !== "loading" && s !== "missing";
    if (s && s !== "loading" && s !== "missing") {
      if (cur !== s) {
        if (built) { scene.remove(built.g); disposeGroup(built.g); built = null; }
        cur = s; curPath = path; built = build(s); scene.add(built.g); lastRow = -1;
        fillPick(s.single || null);
        canvas.style.cursor = s.single ? "default" : "grab";
        if (s.single) { lastView = s.single; snap(s.single); }
        applyFlip();
        buildTrail(s);
        orbit.target.set(0, 0.52 * (s.height_in || 70), 0);
      }
      return true;
    }
    if (!s) {
      const gen = (fetchGen[path] = (fetchGen[path] || 0) + 1);
      store[path] = "loading";
      fetch("/" + path, { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)).catch(() => null).then((d) => {
        if (fetchGen[path] !== gen) return;
        store[path] = d || "missing";
        window.dispatchEvent(new Event("avatar3d"));
      });
    }
    return false;
  },
  // Drop cached 3D data and GPU resources for a path so rebuilt avatar3d.json reloads immediately
  invalidate(path) {
    if (!path) return;
    fetchGen[path] = (fetchGen[path] || 0) + 1;
    delete store[path];
    if (curPath === path) {
      if (built) { scene.remove(built.g); disposeGroup(built.g); }
      if (TRAIL.mesh) {
        scene.remove(TRAIL.mesh);
        if (TRAIL.mesh.geometry) TRAIL.mesh.geometry.dispose();
        if (TRAIL.mesh.material) TRAIL.mesh.material.dispose();
        TRAIL.mesh = null; TRAIL.n = 0; TRAIL.key = "";
      }
      cur = null; curPath = null; built = null; lastRow = -1;
    }
    if (ghost.path === path) {
      if (ghost.o) { scene.remove(ghost.o.g); disposeGroup(ghost.o.g); }
      ghost.path = null; ghost.data = null; ghost.o = null;
    }
    window.dispatchEvent(new Event("avatar3d"));
  },
  status(path) {
    const s = store[path];
    if (!s) return "idle";
    if (s === "loading" || s === "missing") return s;
    return "ready";
  },
  // on: show the 3D body; split: on the right half of the stage, with the video on the left
  show(on, split) {
    const want = on ? "block" : "none";
    const wasSplit = canvas.classList.contains("split");
    canvas.classList.toggle("split", !!split);
    if (canvas.style.display !== want || wasSplit !== !!split) { canvas.style.display = want; viewBar.hidden = !on; if (on) { resize(); render(); } }
  },
  setRow(view, frame, o) {
    if (!cur) return;
    if (view !== lastView) { lastView = view; snap(view); }
    const rows = cur.rows[view] || cur.rows["face-on"];
    lastRow = rows[Math.min(rows.length - 1, Math.max(0, frame))];
    setTrail(lastRow, o);
    refresh();
  },
  // view only: draw the whole scene flipped left to right (on top of the left-hander flip)
  setMirror(on) { mirrorOn = !!on; applyFlip(); },
  // path to the second golfer's avatar3d.json (or null), the row of theirs to show, and
  // {curRow0, ghostRow0}: each golfer's address row, used to tell if one is a mirror image of the other
  rowsOf(path, view) { const d = store[path]; return d && d !== "loading" && d !== "missing" ? d.rows[view] || d.rows["face-on"] : null; },
    setGhost(path, row, o) { const f = setGhost(path, row, o); render(); return f; },
  orbit, snap, refresh, glide, viewBar,
};
window.dispatchEvent(new Event("avatar3d"));
