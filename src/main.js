import * as THREE from 'three';

/* ============================== helpers ============================== */
const $ = id => document.getElementById(id);
const rand = (a, b) => a + Math.random() * (b - a);
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const lerp = (a, b, t) => a + (b - a) * t;
let seed = 1337;
const srand = () => { seed = (seed * 16807) % 2147483647; return (seed - 1) / 2147483646; };

const S = 36;                       // arena half-size
const GREEN = 0x00ff7a, CYAN = 0x27e8ff, RED = 0xff2a55;

/* ============================== renderer / scene ============================== */
const renderer = new THREE.WebGLRenderer({ antialias: true });
renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
renderer.setSize(innerWidth, innerHeight);
$('game').appendChild(renderer.domElement);

const scene = new THREE.Scene();
scene.background = new THREE.Color(0x000504);
scene.fog = new THREE.FogExp2(0x00110a, 0.028);

const camera = new THREE.PerspectiveCamera(78, innerWidth / innerHeight, 0.05, 200);
camera.rotation.order = 'YXZ';
scene.add(camera);

scene.add(new THREE.AmbientLight(0x1c3a2c, 1.4));
scene.add(new THREE.HemisphereLight(0x55ffaa, 0x001008, 0.5));
for (const [x, z, c] of [[-24, -24, GREEN], [24, -24, CYAN], [-24, 24, CYAN], [24, 24, GREEN], [0, 0, GREEN]]) {
  const l = new THREE.PointLight(c, 40, 40, 1.6); l.position.set(x, 6, z); scene.add(l);
}
const torch = new THREE.PointLight(0x66ffaa, 8, 12, 1.5); camera.add(torch);

addEventListener('resize', () => {
  renderer.setSize(innerWidth, innerHeight);
  camera.aspect = innerWidth / innerHeight; camera.updateProjectionMatrix();
});

/* ============================== procedural binary textures ============================== */
function makeBinaryTex(color, density) {
  const c = document.createElement('canvas'); c.width = c.height = 256;
  const g = c.getContext('2d');
  g.fillStyle = '#000'; g.fillRect(0, 0, 256, 256);
  g.font = 'bold 18px monospace'; g.textBaseline = 'top';
  for (let y = 0; y < 16; y++) for (let x = 0; x < 16; x++) {
    if (Math.random() > density) continue;
    g.globalAlpha = 0.15 + Math.random() * 0.85;
    g.fillStyle = color;
    g.fillText(Math.random() < 0.5 ? '0' : '1', x * 16 + 3, y * 16);
  }
  g.globalAlpha = 1; g.strokeStyle = color + '55'; g.strokeRect(0.5, 0.5, 255, 255);
  const t = new THREE.CanvasTexture(c);
  t.wrapS = t.wrapT = THREE.RepeatWrapping; t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 4;
  return t;
}
const texFloor = makeBinaryTex('#00ff7a', 0.55);
const texWall = makeBinaryTex('#00ff7a', 0.85);
const texCrate = makeBinaryTex('#27e8ff', 0.8);

function binMat(base, rx, ry, emis) {
  const t = base.clone(); t.needsUpdate = true; t.repeat.set(rx, ry);
  return new THREE.MeshStandardMaterial({
    map: t, emissiveMap: t, emissive: new THREE.Color(emis), emissiveIntensity: 0.9,
    color: 0x0a1a12, roughness: 0.9, metalness: 0.1
  });
}

/* ============================== world ============================== */
const colliders = [];     // {minx,maxx,minz,maxz,top}
const worldMeshes = [];

const floorMat = binMat(texFloor, 22, 22, GREEN);
const floor = new THREE.Mesh(new THREE.PlaneGeometry(S * 2 + 4, S * 2 + 4), floorMat);
floor.rotation.x = -Math.PI / 2; scene.add(floor); worldMeshes.push(floor);

function addBox(x, z, w, d, h, tex, col) {
  const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), binMat(tex, Math.max(w, d) / 4, h / 4, col));
  m.position.set(x, h / 2, z); scene.add(m); worldMeshes.push(m);
  colliders.push({ minx: x - w / 2, maxx: x + w / 2, minz: z - d / 2, maxz: z + d / 2, top: h });
  const e = new THREE.LineSegments(new THREE.EdgesGeometry(m.geometry),
    new THREE.LineBasicMaterial({ color: col, transparent: true, opacity: 0.7 }));
  e.position.copy(m.position); scene.add(e);
}

// perimeter walls
addBox(0, -S - 1, S * 2 + 4, 2, 12, texWall, GREEN);
addBox(0, S + 1, S * 2 + 4, 2, 12, texWall, GREEN);
addBox(-S - 1, 0, 2, S * 2, 12, texWall, GREEN);
addBox(S + 1, 0, 2, S * 2, 12, texWall, GREEN);
// pillars
for (const [x, z] of [[-12, -12], [12, -12], [-12, 12], [12, 12]]) addBox(x, z, 2.4, 2.4, 9, texWall, GREEN);
// cover
const heights = [1.2, 1.2, 2.4, 2.4, 4];
for (let i = 0, tries = 0; i < 34 && tries < 400; tries++) {
  const w = 2 + srand() * 3.5, d = 2 + srand() * 3.5, h = heights[Math.floor(srand() * heights.length)];
  const x = (srand() * 2 - 1) * (S - 5), z = (srand() * 2 - 1) * (S - 5);
  if (Math.hypot(x, z - 8) < 7) continue;
  if (colliders.some(c => x + w / 2 + 2 > c.minx && x - w / 2 - 2 < c.maxx && z + d / 2 + 2 > c.minz && z - d / 2 - 2 < c.maxz)) continue;
  addBox(x, z, w, d, h, texCrate, CYAN); i++;
}

function canMove(x, z, y, r) {
  for (const c of colliders)
    if (y < c.top - 0.35 && x > c.minx - r && x < c.maxx + r && z > c.minz - r && z < c.maxz + r) return false;
  return true;
}
function groundAt(x, z, y, r) {
  let g = 0;
  for (const c of colliders)
    if (c.top <= y + 0.35 && c.top > g && x > c.minx - r && x < c.maxx + r && z > c.minz - r && z < c.maxz + r) g = c.top;
  return g;
}

/* ============================== audio (all synthesised) ============================== */
let AC;
const audio = () => { if (!AC) AC = new (window.AudioContext || window.webkitAudioContext)(); if (AC.state === 'suspended') AC.resume(); return AC; };
function noise(dur, freq, vol, type = 'lowpass') {
  const a = audio(), n = Math.floor(a.sampleRate * dur), b = a.createBuffer(1, n, a.sampleRate), d = b.getChannelData(0);
  for (let i = 0; i < n; i++) d[i] = (Math.random() * 2 - 1) * Math.pow(1 - i / n, 3);
  const s = a.createBufferSource(); s.buffer = b;
  const f = a.createBiquadFilter(); f.type = type; f.frequency.value = freq;
  const g = a.createGain(); g.gain.value = vol;
  s.connect(f); f.connect(g); g.connect(a.destination); s.start();
}
function tone(freq, dur, vol, type = 'square', to = freq) {
  const a = audio(), o = a.createOscillator(), g = a.createGain();
  o.type = type; o.frequency.setValueAtTime(freq, a.currentTime);
  o.frequency.exponentialRampToValueAtTime(Math.max(20, to), a.currentTime + dur);
  g.gain.setValueAtTime(vol, a.currentTime); g.gain.exponentialRampToValueAtTime(0.0001, a.currentTime + dur);
  o.connect(g); g.connect(a.destination); o.start(); o.stop(a.currentTime + dur);
}
const sfx = {
  shot() { noise(0.12, 2200, 0.5); tone(180, 0.08, 0.25, 'sawtooth', 60); },
  enemyShot(d) { const v = clamp(0.25 - d / 200, 0.03, 0.25); noise(0.1, 1200, v); },
  hit(head) { tone(head ? 1800 : 1100, 0.05, 0.12, 'square'); },
  kill() { tone(500, 0.07, 0.12, 'square', 900); setTimeout(() => tone(900, 0.1, 0.12, 'square', 1500), 60); },
  hurt() { tone(120, 0.18, 0.3, 'sawtooth', 50); },
  reload() { tone(700, 0.03, 0.12); setTimeout(() => tone(500, 0.04, 0.12), 700); setTimeout(() => tone(900, 0.04, 0.14), 1500); },
  empty() { tone(300, 0.03, 0.1); },
  oc() { tone(200, 0.6, 0.25, 'sine', 1400); },
  ocEnd() { tone(1200, 0.5, 0.2, 'sine', 120); },
  wave() { tone(300, 0.15, 0.15, 'square'); setTimeout(() => tone(450, 0.15, 0.15, 'square'), 150); setTimeout(() => tone(700, 0.3, 0.15, 'square'), 300); }
};

/* ============================== digit particles & tracers ============================== */
function digitMat(ch, color) {
  const c = document.createElement('canvas'); c.width = c.height = 64;
  const g = c.getContext('2d'); g.font = 'bold 56px monospace'; g.textAlign = 'center'; g.textBaseline = 'middle';
  g.shadowColor = color; g.shadowBlur = 10; g.fillStyle = color; g.fillText(ch, 32, 34);
  return new THREE.SpriteMaterial({ map: new THREE.CanvasTexture(c), transparent: true, depthWrite: false });
}
const digitMats = {};
for (const [name, col] of [['g', '#00ff7a'], ['r', '#ff2a55'], ['c', '#27e8ff']])
  digitMats[name] = [digitMat('0', col), digitMat('1', col)];

const particles = [];
function burst(pos, n, col, speed, size = 0.28) {
  for (let i = 0; i < n; i++) {
    const s = new THREE.Sprite(digitMats[col][Math.random() < 0.5 ? 0 : 1]);
    s.position.copy(pos); s.scale.setScalar(size);
    const v = new THREE.Vector3(rand(-1, 1), rand(0.2, 1.4), rand(-1, 1)).normalize().multiplyScalar(speed * rand(0.4, 1));
    scene.add(s); particles.push({ s, v, life: rand(0.5, 1.2), max: 1.2, size });
  }
}
const tracers = [];
function tracer(a, b, color) {
  const geo = new THREE.BufferGeometry().setFromPoints([a, b]);
  const mat = new THREE.LineBasicMaterial({ color, transparent: true, opacity: 0.9 });
  const l = new THREE.Line(geo, mat); scene.add(l); tracers.push({ l, life: 0.07 });
}

/* ============================== player ============================== */
const P = { pos: new THREE.Vector3(0, 0, 8), vel: new THREE.Vector3(), yaw: 0, pitch: 0, ground: true, hp: 100, lastHit: -99, r: 0.4, eye: 1.7, shake: 0 };
const keys = {};
let firing = false, ads = false, adsT = 0, state = 'menu', T = 0;
const W = { mag: 30, size: 30, reserve: 180, reloading: 0, cd: 0, bloom: 0, kick: 0 };
const G = { score: 0, wave: 0, toSpawn: 0, spawnT: 0, nextWave: 2, kills: 0 };
const OC = { charge: 0, active: false, left: 0 };
let timeScale = 1;

function movePlayer(dt) {
  const f = (keys.KeyW ? 1 : 0) - (keys.KeyS ? 1 : 0), s = (keys.KeyD ? 1 : 0) - (keys.KeyA ? 1 : 0);
  const sprint = keys.ShiftLeft && f > 0 && !ads;
  const speed = (sprint ? 8.8 : 5.6) * (ads ? 0.6 : 1);
  const sin = Math.sin(P.yaw), cos = Math.cos(P.yaw);
  let wx = -sin * f + cos * s, wz = -cos * f - sin * s;
  const len = Math.hypot(wx, wz); if (len) { wx /= len; wz /= len; }
  const k = Math.min(1, (P.ground ? 12 : 3) * dt);
  P.vel.x += (wx * speed - P.vel.x) * k; P.vel.z += (wz * speed - P.vel.z) * k;
  if (keys.Space && P.ground) { P.vel.y = 7.6; P.ground = false; }

  const mv = (dx, dz) => canMove(P.pos.x + dx, P.pos.z + dz, P.pos.y, P.r);
  if (mv(P.vel.x * dt, 0)) P.pos.x += P.vel.x * dt; else P.vel.x = 0;
  if (mv(0, P.vel.z * dt)) P.pos.z += P.vel.z * dt; else P.vel.z = 0;

  P.vel.y -= 22 * dt; P.pos.y += P.vel.y * dt;
  const gh = groundAt(P.pos.x, P.pos.z, P.pos.y, P.r);
  if (P.pos.y <= gh && P.vel.y <= 0) { P.pos.y = gh; P.vel.y = 0; P.ground = true; } else P.ground = false;
  if (P.pos.y < 0) { P.pos.y = 0; P.vel.y = 0; P.ground = true; }
}

/* ============================== viewmodel ============================== */
const gun = new THREE.Group();
{
  const dark = new THREE.MeshStandardMaterial({ color: 0x0b0f0d, roughness: 0.5, metalness: 0.8 });
  const glow = new THREE.MeshBasicMaterial({ color: GREEN });
  const part = (w, h, d, x, y, z, m = dark, rx = 0) => { const b = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), m); b.position.set(x, y, z); b.rotation.x = rx; gun.add(b); return b; };
  part(0.07, 0.11, 0.5, 0, 0, 0);
  part(0.03, 0.03, 0.36, 0, 0.02, -0.4);
  part(0.05, 0.14, 0.08, 0, -0.11, 0.02, dark, 0.15);
  part(0.05, 0.09, 0.2, 0, -0.02, 0.33);
  part(0.072, 0.005, 0.3, 0, 0.0575, -0.02, glow);
  part(0.02, 0.03, 0.02, 0, 0.075, -0.17);
  part(0.02, 0.03, 0.02, 0, 0.075, 0.12);
  part(0.06, 0.06, 0.2, 0, -0.075, -0.22, new THREE.MeshStandardMaterial({ color: 0x0a2a1a, roughness: 0.8 }));
}
const flash = new THREE.Mesh(new THREE.PlaneGeometry(0.22, 0.22),
  new THREE.MeshBasicMaterial({ color: 0xaaffcc, transparent: true, opacity: 0.95, blending: THREE.AdditiveBlending, depthWrite: false, side: THREE.DoubleSide }));
flash.position.set(0, 0.02, -0.64); flash.visible = false; gun.add(flash);
camera.add(gun);
let flashT = 0;

/* ============================== weapon ============================== */
const ray = new THREE.Raycaster();
function reload() {
  if (W.reloading > 0 || W.mag === W.size || W.reserve <= 0) return;
  W.reloading = 1.7; sfx.reload();
}
function shoot() {
  W.mag--; W.cd = 1 / 11; W.kick = 1; W.bloom = Math.min(0.03, W.bloom + 0.004);
  const moving = Math.hypot(P.vel.x, P.vel.z) > 1;
  const spread = (ads ? 0.003 : 0.016) + (moving ? 0.01 : 0) + (P.ground ? 0 : 0.03) + W.bloom;
  P.pitch += 0.0065 + Math.random() * 0.002; P.yaw += rand(-0.0018, 0.0018);
  sfx.shot(); flash.visible = true; flashT = 0.04; flash.rotation.z = Math.random() * 6;

  camera.updateMatrixWorld(true);
  const dir = new THREE.Vector3((Math.random() - 0.5) * spread * 2, (Math.random() - 0.5) * spread * 2, -1).normalize().applyQuaternion(camera.quaternion);
  ray.set(camera.position, dir); ray.far = 120;
  const targets = worldMeshes.slice(); for (const e of enemies) targets.push(...e.hit);
  const hits = ray.intersectObjects(targets, false);
  const muzzle = gun.localToWorld(new THREE.Vector3(0, 0.02, -0.6));
  const end = hits.length ? hits[0].point : camera.position.clone().addScaledVector(dir, 100);
  tracer(muzzle, end, 0x9dffc8);
  if (!hits.length) return;
  const h = hits[0], e = h.object.userData.enemy;
  if (e) {
    const head = !!h.object.userData.head;
    damageEnemy(e, head ? 70 : 26, head, h.point);
  } else burst(h.point, 4, 'g', 2.5, 0.16);
  if (W.mag === 0) reload();
}

/* ============================== enemies ============================== */
const enemies = [];
const eBody = new THREE.BoxGeometry(0.7, 1.1, 0.4), eHead = new THREE.BoxGeometry(0.42, 0.42, 0.42),
  eLeg = new THREE.BoxGeometry(0.5, 0.7, 0.3), eArm = new THREE.BoxGeometry(0.1, 0.1, 0.6);
const eEdgeMat = new THREE.LineBasicMaterial({ color: 0xff7a96, transparent: true, opacity: 0.9 });
const baseEnemyMat = new THREE.MeshStandardMaterial({ color: 0x1a0309, emissive: RED, emissiveIntensity: 0.5, roughness: 0.6, metalness: 0.3 });

const labelMats = [];
for (let i = 0; i < 8; i++) {
  const c = document.createElement('canvas'); c.width = 256; c.height = 48;
  const g = c.getContext('2d'); g.font = 'bold 34px monospace'; g.textAlign = 'center'; g.textBaseline = 'middle';
  g.shadowColor = '#ff2a55'; g.shadowBlur = 10; g.fillStyle = '#ff5f7e';
  let s = ''; for (let k = 0; k < 8; k++) s += Math.random() < 0.5 ? '0' : '1';
  g.fillText(s, 128, 26);
  labelMats.push(new THREE.SpriteMaterial({ map: new THREE.CanvasTexture(c), transparent: true, depthWrite: false }));
}

function spawnEnemy() {
  let x = 0, z = 0;
  for (let i = 0; i < 40; i++) {
    x = rand(-S + 3, S - 3); z = rand(-S + 3, S - 3);
    if (Math.hypot(x - P.pos.x, z - P.pos.z) > 22 && canMove(x, z, 0, 0.6)) break;
  }
  const mat = baseEnemyMat.clone();
  const g = new THREE.Group(); g.position.set(x, 0, z);
  const mk = (geo, px, py, pz, head = false) => {
    const m = new THREE.Mesh(geo, mat); m.position.set(px, py, pz); m.userData.head = head;
    m.add(new THREE.LineSegments(new THREE.EdgesGeometry(geo), eEdgeMat)); g.add(m); return m;
  };
  const body = mk(eBody, 0, 1.25, 0), hd = mk(eHead, 0, 2.0, 0, true), legs = mk(eLeg, 0, 0.35, 0), arm = mk(eArm, 0.42, 1.35, 0.3);
  const label = new THREE.Sprite(labelMats[0]); label.scale.set(1.5, 0.28, 1); label.position.y = 2.6; g.add(label);
  scene.add(g);
  const hp = 100 + G.wave * 12;
  const e = { g, mat, label, hit: [body, hd, legs, arm], hp, max: hp, speed: Math.min(5, 2.8 + G.wave * 0.15), cd: rand(1, 2.2), phase: rand(0, 6), dir: Math.random() < 0.5 ? 1 : -1, glitch: 0, flash: 0 };
  for (const m of e.hit) m.userData.enemy = e;
  enemies.push(e);
}

function damageEnemy(e, dmg, head, point) {
  e.hp -= dmg; e.flash = 1;
  const h = $('hit'); h.className = head ? 'head' : ''; h.style.transition = 'none'; h.style.opacity = 1;
  setTimeout(() => { h.style.transition = 'opacity .25s'; h.style.opacity = 0; }, 30);
  sfx.hit(head); burst(point, 3, 'r', 2, 0.16);
  if (e.hp <= 0) killEnemy(e, head);
}
function killEnemy(e, head) {
  const i = enemies.indexOf(e); if (i < 0) return; enemies.splice(i, 1);
  burst(e.g.position.clone().setY(1.3), 36, 'r', 5.5);
  scene.remove(e.g); e.mat.dispose();
  const pts = head ? 150 : 100; G.score += pts; G.kills++;
  if (!OC.active) OC.charge = Math.min(100, OC.charge + (head ? 30 : 22));
  sfx.kill();
  const f = document.createElement('div'); f.textContent = (head ? '[HEADSHOT] ' : '[PURGED] ') + '+' + pts;
  const feed = $('feed'); feed.prepend(f); setTimeout(() => f.remove(), 3000); while (feed.children.length > 5) feed.lastChild.remove();
}

function hasLOS(from, to) {
  const d = to.clone().sub(from), dist = d.length();
  ray.set(from, d.normalize()); ray.far = dist;
  return ray.intersectObjects(worldMeshes, false).length === 0;
}

function updateEnemies(dt) {
  const eye = new THREE.Vector3(P.pos.x, P.pos.y + P.eye, P.pos.z);
  for (const e of enemies) {
    const p = e.g.position, dx = P.pos.x - p.x, dz = P.pos.z - p.z, dist = Math.hypot(dx, dz) || 1;
    e.g.rotation.y = Math.atan2(dx, dz);
    const fx = dx / dist, fz = dz / dist;
    let mx = 0, mz = 0;
    if (dist > 15) { mx = fx; mz = fz; } else if (dist < 8) { mx = -fx; mz = -fz; }
    e.phase += dt; if (Math.sin(e.phase * 0.7) > 0.98) e.dir *= -1;
    mx += -fz * e.dir * 0.8; mz += fx * e.dir * 0.8;
    const ml = Math.hypot(mx, mz) || 1; mx = mx / ml * e.speed * dt; mz = mz / ml * e.speed * dt;
    if (canMove(p.x + mx, p.z, 0, 0.45)) p.x += mx; else e.dir *= -1;
    if (canMove(p.x, p.z + mz, 0, 0.45)) p.z += mz; else e.dir *= -1;
    for (const o of enemies) if (o !== e) {
      const ox = p.x - o.g.position.x, oz = p.z - o.g.position.z, od = Math.hypot(ox, oz);
      if (od > 0 && od < 1.1) { p.x += ox / od * dt * 2; p.z += oz / od * dt * 2; }
    }
    p.y = Math.abs(Math.sin(T * 6 + e.phase)) * 0.06;

    e.flash = Math.max(0, e.flash - dt * 6); e.mat.emissiveIntensity = 0.5 + e.flash * 2.5;
    e.glitch -= dt; if (e.glitch <= 0) { e.label.material = labelMats[Math.floor(Math.random() * labelMats.length)]; e.glitch = rand(0.1, 0.4); }

    e.cd -= dt;
    if (e.cd <= 0 && dist < 45) {
      const from = new THREE.Vector3(p.x, 1.6, p.z);
      if (hasLOS(from, eye)) {
        e.cd = rand(0.5, 1.2) + Math.min(0.6, G.wave * 0.02) * 0;
        sfx.enemyShot(dist);
        const m = from.clone().add(new THREE.Vector3(fx * 0.5, -0.2, fz * 0.5));
        const hitChance = clamp(0.8 - dist / 55 + G.wave * 0.01, 0.15, 0.75);
        const miss = new THREE.Vector3(rand(-1, 1), rand(-0.6, 0.6), rand(-1, 1));
        if (Math.random() < hitChance) { tracer(m, eye, 0xff5f7e); hurt(5 + G.wave * 0.6); }
        else tracer(m, eye.clone().add(miss), 0xff5f7e);
      } else e.cd = 0.25;
    }
  }
}

/* ============================== damage / death ============================== */
function hurt(d) {
  P.hp -= d; P.lastHit = T; P.shake = Math.min(0.06, P.shake + 0.02); sfx.hurt();
  const v = $('vig'); v.style.transition = 'none'; v.style.opacity = 0.95;
  setTimeout(() => { v.style.transition = 'opacity .7s'; v.style.opacity = 0; }, 30);
  if (P.hp <= 0) die();
}
function die() {
  P.hp = 0; state = 'dead'; document.exitPointerLock();
  let best = 0; try { best = +localStorage.getItem('ns_best') || 0; if (G.score > best) { best = G.score; localStorage.setItem('ns_best', best); } } catch (e) { best = Math.max(best, G.score); }
  $('dw').textContent = G.wave; $('ds').textContent = G.score; $('db').textContent = best;
  $('dead').classList.remove('hide'); document.body.classList.remove('oc', 'ads');
}

/* ============================== waves / overclock ============================== */
function banner(t) { const b = $('banner'); b.textContent = t; b.classList.add('show'); setTimeout(() => b.classList.remove('show'), 2200); }
function updateWaves(dt) {
  if (G.toSpawn === 0 && enemies.length === 0) {
    G.nextWave -= dt;
    if (G.nextWave <= 0) {
      G.wave++; G.toSpawn = 4 + G.wave * 2; G.nextWave = 4;
      W.reserve = Math.min(300, W.reserve + 60); P.hp = Math.min(100, P.hp + 30);
      banner('WAVE ' + G.wave); sfx.wave();
    }
  }
  G.spawnT -= dt;
  if (G.toSpawn > 0 && G.spawnT <= 0 && enemies.length < Math.min(10, 5 + G.wave)) { spawnEnemy(); G.toSpawn--; G.spawnT = 0.9; }
}
function toggleOC() {
  if (OC.active || OC.charge < 100) return;
  OC.active = true; OC.left = 5; document.body.classList.add('oc'); sfx.oc(); banner('OVERCLOCK');
}

/* ============================== input ============================== */
addEventListener('keydown', e => {
  keys[e.code] = true;
  if (state !== 'play') return;
  if (e.code === 'KeyR') reload();
  if (e.code === 'KeyQ') toggleOC();
  if (e.code === 'Space') e.preventDefault();
});
addEventListener('keyup', e => { keys[e.code] = false; });
addEventListener('mousedown', e => {
  if (state !== 'play') return;
  if (e.button === 0) firing = true;
  if (e.button === 2) { ads = true; document.body.classList.add('ads'); }
});
addEventListener('mouseup', e => {
  if (e.button === 0) firing = false;
  if (e.button === 2) { ads = false; document.body.classList.remove('ads'); }
});
addEventListener('contextmenu', e => e.preventDefault());
addEventListener('mousemove', e => {
  if (state !== 'play') return;
  const s = 0.0022 * (ads ? 0.6 : 1);
  P.yaw -= e.movementX * s; P.pitch = clamp(P.pitch - e.movementY * s, -1.5, 1.5);
});
function lock() { try { const r = renderer.domElement.requestPointerLock(); if (r && r.catch) r.catch(() => { }); } catch (e) { } }
$('menu').addEventListener('click', lock);
$('dead').addEventListener('click', () => location.reload());
document.addEventListener('pointerlockchange', () => {
  if (document.pointerLockElement) { state = 'play'; $('menu').classList.add('hide'); }
  else if (state === 'play') {
    state = 'paused'; firing = false; ads = false; document.body.classList.remove('ads');
    for (const k in keys) keys[k] = false;
    $('menusub').textContent = 'PAUSED'; $('menu').classList.remove('hide');
  }
});

/* ============================== main loop ============================== */
function update(dt) {
  T += dt;
  if (OC.active) {
    OC.left -= dt; OC.charge = Math.max(0, OC.left / 5 * 100); timeScale = 0.25;
    if (OC.left <= 0) { OC.active = false; OC.charge = 0; timeScale = 1; document.body.classList.remove('oc'); sfx.ocEnd(); }
  } else timeScale = 1;
  const wdt = dt * timeScale;

  movePlayer(dt);

  // weapon
  W.cd -= dt; W.bloom = Math.max(0, W.bloom - dt * 0.05); W.kick = Math.max(0, W.kick - dt * 12);
  if (W.reloading > 0) {
    W.reloading -= dt;
    if (W.reloading <= 0) { const take = Math.min(W.size - W.mag, W.reserve); W.mag += take; W.reserve -= take; }
  }
  if (firing && W.cd <= 0 && W.reloading <= 0) { if (W.mag > 0) shoot(); else if (W.reserve > 0) reload(); else { sfx.empty(); W.cd = 0.3; } }
  if (flashT > 0) { flashT -= dt; if (flashT <= 0) flash.visible = false; }
  adsT += ((ads && W.reloading <= 0 ? 1 : 0) - adsT) * Math.min(1, dt * 12);

  // viewmodel + camera
  const sp = Math.hypot(P.vel.x, P.vel.z) / 6;
  const bob = Math.sin(T * 10) * 0.006 * (P.ground ? sp : 0) * (1 - adsT * 0.8);
  const rel = W.reloading > 0 ? Math.sin((1 - W.reloading / 1.7) * Math.PI) : 0;
  gun.position.set(lerp(0.2, 0, adsT) + Math.cos(T * 5) * 0.003 * sp, lerp(-0.21, -0.135, adsT) + bob - rel * 0.12, lerp(-0.5, -0.38, adsT) + W.kick * 0.05);
  gun.rotation.x = W.kick * 0.06 - rel * 0.9;
  camera.fov = lerp(78, 50, adsT); camera.updateProjectionMatrix();
  P.shake = Math.max(0, P.shake - dt * 0.08);
  camera.position.set(P.pos.x, P.pos.y + P.eye, P.pos.z);
  camera.rotation.set(P.pitch + rand(-1, 1) * P.shake, P.yaw + rand(-1, 1) * P.shake, 0);

  // world
  updateEnemies(wdt);
  updateWaves(dt);
  if (T - P.lastHit > 5 && P.hp < 100) P.hp = Math.min(100, P.hp + 18 * dt);

  for (let i = particles.length - 1; i >= 0; i--) {
    const p = particles[i]; p.life -= wdt; p.v.y -= 9 * wdt;
    p.s.position.addScaledVector(p.v, wdt);
    if (p.s.position.y < 0.05) { p.s.position.y = 0.05; p.v.set(0, 0, 0); }
    p.s.scale.setScalar(p.size * clamp(p.life / 0.5, 0, 1));
    if (p.life <= 0) { scene.remove(p.s); particles.splice(i, 1); }
  }
  for (let i = tracers.length - 1; i >= 0; i--) {
    const t = tracers[i]; t.life -= dt; t.l.material.opacity = t.life / 0.07;
    if (t.life <= 0) { scene.remove(t.l); t.l.geometry.dispose(); t.l.material.dispose(); tracers.splice(i, 1); }
  }

  // HUD
  $('hpf').style.width = P.hp + '%'; $('hpt').textContent = Math.ceil(P.hp);
  $('hpf').style.background = P.hp < 35 ? '#ff2a55' : '';
  $('ammo').textContent = W.mag; $('res').textContent = '/ ' + W.reserve;
  $('rel').textContent = W.reloading > 0 ? 'RELOADING' : (W.mag === 0 && W.reserve === 0 ? 'NO AMMO' : (W.mag <= 8 ? 'LOW AMMO' : ''));
  $('wave').textContent = G.wave; $('score').textContent = G.score;
  $('ocf').style.width = OC.charge + '%'; $('oct').textContent = OC.active ? 'ACTIVE' : (OC.charge >= 100 ? 'READY' : Math.floor(OC.charge) + '%');
  $('ocwrap').classList.toggle('ready', OC.charge >= 100 && !OC.active);
}

let last = performance.now();
function frame(now) {
  requestAnimationFrame(frame);
  const dt = Math.min(0.05, (now - last) / 1000); last = now;
  floorMat.map.offset.y -= dt * (OC.active ? 0.02 : 0.08);   // falling binary "rain" on the floor
  if (state === 'play') update(dt);
  renderer.render(scene, camera);
}
camera.position.set(P.pos.x, P.eye, P.pos.z);
requestAnimationFrame(frame);
