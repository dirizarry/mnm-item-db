// Zone-geometry viewer: loads compact .mesh binaries (MNMZ v1) produced by
// client_re/zone_geometry.py --web and renders them with three.js. Height-shaded
// so the top-down view reads like a relief map; orbit to inspect in 3D.
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";

const GEOM_DIR = "geometry/";
const els = {
  canvas: document.getElementById("viewport"),
  select: document.getElementById("zone-select"),
  loading: document.getElementById("loading"),
  stat: document.getElementById("stat"),
  btnTop: document.getElementById("btn-top"),
  btnPersp: document.getElementById("btn-persp"),
  btnWire: document.getElementById("btn-wire"),
  btnFit: document.getElementById("btn-fit"),
};

let renderer, scene, camera, controls;
let current = null; // { mesh, sphere }
let wireframe = false;

function initThree() {
  renderer = new THREE.WebGLRenderer({ canvas: els.canvas, antialias: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  scene = new THREE.Scene();
  scene.background = new THREE.Color(0x101016);

  const wrap = els.canvas.parentElement;
  camera = new THREE.PerspectiveCamera(55, wrap.clientWidth / wrap.clientHeight, 1, 500000);
  camera.position.set(0, 2000, 0.01);

  controls = new OrbitControls(camera, els.canvas);
  controls.enableDamping = true;
  controls.dampingFactor = 0.1;

  scene.add(new THREE.HemisphereLight(0xbcd0ff, 0x2a2a30, 1.1));
  const sun = new THREE.DirectionalLight(0xffffff, 1.4);
  sun.position.set(1, 2, 1.3);
  scene.add(sun);

  resize();
  window.addEventListener("resize", resize);
  animate();
}

function resize() {
  const wrap = els.canvas.parentElement;
  renderer.setSize(wrap.clientWidth, wrap.clientHeight, false);
  camera.aspect = wrap.clientWidth / wrap.clientHeight;
  camera.updateProjectionMatrix();
}

function animate() {
  requestAnimationFrame(animate);
  controls.update();
  renderer.render(scene, camera);
}

// Parse MNMZ binary: 'MNMZ' | u32 ver | u32 vCount | u32 tCount | f32 verts | u32 idx
function parseMesh(buf) {
  const dv = new DataView(buf);
  const magic = String.fromCharCode(dv.getUint8(0), dv.getUint8(1), dv.getUint8(2), dv.getUint8(3));
  if (magic !== "MNMZ") throw new Error("bad mesh magic: " + magic);
  const vCount = dv.getUint32(8, true);
  const tCount = dv.getUint32(12, true);
  let off = 16;
  const positions = new Float32Array(buf, off, vCount * 3);
  off += vCount * 3 * 4;
  const indices = new Uint32Array(buf, off, tCount * 3);
  return { positions, indices, vCount, tCount };
}

// Vertex-color by height (Y) using the same terrain ramp as the PNG relief.
const RAMP = [
  [30, 50, 90], [40, 110, 90], [90, 150, 80],
  [150, 150, 90], [170, 130, 90], [220, 220, 210],
].map((c) => c.map((v) => v / 255));

function heightColors(positions) {
  const n = positions.length / 3;
  const ys = new Float32Array(n);
  for (let i = 0; i < n; i++) ys[i] = positions[i * 3 + 1];
  const sorted = Float32Array.from(ys).sort();
  const lo = sorted[Math.floor(n * 0.02)];
  const hi = sorted[Math.floor(n * 0.98)] || lo + 1;
  const colors = new Float32Array(n * 3);
  for (let i = 0; i < n; i++) {
    let t = (ys[i] - lo) / Math.max(hi - lo, 1e-6);
    t = Math.min(1, Math.max(0, t)) * (RAMP.length - 1);
    const i0 = Math.min(RAMP.length - 1, Math.floor(t));
    const i1 = Math.min(RAMP.length - 1, i0 + 1);
    const f = t - i0;
    colors[i * 3] = RAMP[i0][0] * (1 - f) + RAMP[i1][0] * f;
    colors[i * 3 + 1] = RAMP[i0][1] * (1 - f) + RAMP[i1][1] * f;
    colors[i * 3 + 2] = RAMP[i0][2] * (1 - f) + RAMP[i1][2] * f;
  }
  return colors;
}

async function loadZone(entry) {
  els.loading.textContent = `Loading ${entry.label}… (${(entry.vertices / 1000) | 0}k verts)`;
  els.loading.style.display = "flex";
  if (current) {
    scene.remove(current.mesh);
    current.mesh.geometry.dispose();
    current.mesh.material.dispose();
    current = null;
  }
  let buf;
  try {
    buf = await (await fetch(GEOM_DIR + entry.mesh)).arrayBuffer();
  } catch (e) {
    els.loading.textContent = "Failed to load " + entry.mesh;
    return;
  }
  const { positions, indices, vCount, tCount } = parseMesh(buf);

  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.BufferAttribute(positions, 3));
  geo.setAttribute("color", new THREE.BufferAttribute(heightColors(positions), 3));
  geo.setIndex(new THREE.BufferAttribute(indices, 1));
  geo.computeVertexNormals();
  geo.computeBoundingSphere();

  const mat = new THREE.MeshLambertMaterial({
    vertexColors: true,
    side: THREE.DoubleSide,
    wireframe,
    flatShading: true,
  });
  const mesh = new THREE.Mesh(geo, mat);
  scene.add(mesh);
  current = { mesh, sphere: geo.boundingSphere };

  els.stat.textContent = `${vCount.toLocaleString()} verts · ${tCount.toLocaleString()} tris`;
  els.loading.style.display = "none";
  fitView(true);
}

function fitView(topDown) {
  if (!current) return;
  const { center, radius } = current.sphere;
  controls.target.copy(center);
  const d = radius * 2.2;
  if (topDown || els.btnTop.classList.contains("active")) {
    camera.position.set(center.x, center.y + d, center.z + 0.001);
  } else {
    camera.position.set(center.x + d * 0.7, center.y + d * 0.6, center.z + d * 0.7);
  }
  camera.near = Math.max(radius / 1000, 0.5);
  camera.far = radius * 20;
  camera.updateProjectionMatrix();
  controls.update();
}

function setView(top) {
  els.btnTop.classList.toggle("active", top);
  els.btnPersp.classList.toggle("active", !top);
  fitView(top);
}

async function init() {
  initThree();
  let manifest;
  try {
    manifest = await (await fetch(GEOM_DIR + "manifest.json")).json();
  } catch (e) {
    els.loading.textContent = "No geometry/manifest.json — run: python client_re/zone_geometry.py --region sea --web";
    return;
  }
  const zones = (manifest.zones || []).filter((z) => z.mesh);
  zones.sort((a, b) => b.vertices - a.vertices);
  for (const z of zones) {
    const opt = document.createElement("option");
    opt.value = z.mesh;
    opt.textContent = `${z.label}  (${(z.vertices / 1000) | 0}k)`;
    els.select.appendChild(opt);
  }
  els.select.addEventListener("change", () => {
    const z = zones.find((x) => x.mesh === els.select.value);
    if (z) loadZone(z);
  });
  els.btnTop.addEventListener("click", () => setView(true));
  els.btnPersp.addEventListener("click", () => setView(false));
  els.btnFit.addEventListener("click", () => fitView());
  els.btnWire.addEventListener("click", () => {
    wireframe = !wireframe;
    els.btnWire.classList.toggle("active", wireframe);
    if (current) current.mesh.material.wireframe = wireframe;
  });

  if (zones.length) loadZone(zones[0]);
  else els.loading.textContent = "No zones in manifest.";
}

init();
