// One lane's 3D hall, drawn from that lane's simulator state: rack inlets and load, floor tiles by cold zone,
// hot aisle glow by hot zone, CRAH and chiller states, pipe flow and the containment doors. The layout is the
// simulator's (params.js). Racks, tiles and load columns are instanced so four halls stay cheap; `quality`
// sets the particle, LED and pipe bead counts, which drop when more lanes are open. The building, airflow
// particles, pipe beads, lights and camera are illustrative.

import * as P from '../sim/params.js';

const COLD_AISLE_Z = [-4.4, 0, 0, 4.4];
const FACE = [-1, 1, -1, 1]; // which way each row's fronts face
const CH_Z = [-3, 0, 3];
export const QUALITY = { high: { particles: 900, leds: 8, beads: 12 }, medium: { particles: 520, leds: 5, beads: 8 }, low: { particles: 300, leds: 3, beads: 5 } };

let shared = null;
function sharedAssets(THREE) {
  if (shared) return shared;
  const tex = (w, h, draw) => { const c = document.createElement('canvas'); c.width = w; c.height = h; draw(c.getContext('2d'), w, h); const t = new THREE.CanvasTexture(c); t.anisotropy = 4; return t; };
  const face = tex(64, 256, (g, w, h) => {
    g.fillStyle = '#1a2026'; g.fillRect(0, 0, w, h);
    for (let i = 0; i < 21; i++) { const y = 8 + i * 11.6; g.fillStyle = i % 6 === 0 ? '#5d6e76' : '#f2f7f8'; g.fillRect(5, y, w - 10, 8.5);
      g.fillStyle = '#20282e'; for (let x = 9; x < w - 9; x += 4) g.fillRect(x, y + 2, 2, 4.5); g.fillStyle = '#9fe8ff'; g.fillRect(w - 12, y + 2, 3, 3); }
    g.strokeStyle = '#8a9aa1'; g.lineWidth = 3; g.strokeRect(1.5, 1.5, w - 3, h - 3);
  });
  const grille = tex(64, 64, (g, w, h) => { g.fillStyle = '#20292e'; g.fillRect(0, 0, w, h); g.fillStyle = '#c6d2d6'; for (let y = 3; y < h; y += 6) g.fillRect(3, y, w - 6, 2.4); });
  const dot = tex(32, 32, g => { const r = g.createRadialGradient(16, 16, 0, 16, 16, 16); r.addColorStop(0, 'rgba(255,255,255,1)'); r.addColorStop(0.35, 'rgba(255,255,255,.8)'); r.addColorStop(1, 'rgba(255,255,255,0)'); g.fillStyle = r; g.fillRect(0, 0, 32, 32); });
  const coil = tex(128, 64, (g, w, h) => { g.fillStyle = '#2b363c'; g.fillRect(0, 0, w, h); g.strokeStyle = '#8fa6ae'; g.lineWidth = 1; for (let x = 2; x < w; x += 3) { g.beginPath(); g.moveTo(x, 2); g.lineTo(x, h - 2); g.stroke(); } });
  shared = { face, grille, dot, coil,
    rackBody: new THREE.BoxGeometry(0.56, 2.0, 1.0), rackFace: new THREE.PlaneGeometry(0.5, 1.86), unit: new THREE.BoxGeometry(1, 1, 1),
    plane: new THREE.PlaneGeometry(1, 1), lamp: new THREE.SphereGeometry(0.09, 14, 10),
    fanDisc: new THREE.CylinderGeometry(0.3, 0.3, 0.07, 28), shroud: new THREE.CylinderGeometry(0.36, 0.36, 0.2, 28, 1, true), blade: new THREE.BoxGeometry(0.58, 0.02, 0.08) };
  return shared;
}

const STOPS = [[18, 0x2f8cff], [22, 0x3fd1c7], [25, 0xeef6f6], [27, 0xffb347], [30, 0xff4b3a]];
export function tempColor(THREE, t, out) {
  if (!out.__stops) out.__stops = STOPS.map(([v, c]) => [v, new THREE.Color(c)]);
  const s = out.__stops;
  if (t <= s[0][0]) return out.copy(s[0][1]);
  for (let i = 1; i < s.length; i++) if (t <= s[i][0]) { const a = s[i - 1], b = s[i]; return out.copy(a[1]).lerp(b[1], (t - a[0]) / (b[0] - a[0])); }
  return out.copy(s[s.length - 1][1]);
}

export function buildLaneHall(THREE, quality = QUALITY.high) {
  const A = sharedAssets(THREE);
  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0x0b1216);
  scene.fog = new THREE.Fog(0x0b1216, 26, 60);
  const V = (x, y, z) => new THREE.Vector3(x, y, z);
  const std = (c, o = {}) => new THREE.MeshStandardMaterial(Object.assign({ color: c, roughness: 0.5, metalness: 0.3 }, o));
  const add = (geo, mat, x, y, z, sx = 1, sy = 1, sz = 1) => { const m = new THREE.Mesh(geo, mat); m.position.set(x, y, z); m.scale.set(sx, sy, sz); scene.add(m); return m; };
  const box = (w, h, d, mat, x, y, z) => add(A.unit, mat, x, y, z, w, h, d);
  const tmp = new THREE.Color(), tmp2 = new THREE.Color(), M4 = new THREE.Matrix4(), Q = new THREE.Quaternion(), S3 = V(1, 1, 1), P3 = V(0, 0, 0);

  // light: bright hall lighting, cold and hot aisle accents, an alarm light
  const hemi = new THREE.HemisphereLight(0xdbeef6, 0x1c262b, 1.15); scene.add(hemi);
  const sun = new THREE.DirectionalLight(0xffffff, 0.85); sun.position.set(6, 14, 9); scene.add(sun);
  const fill = new THREE.DirectionalLight(0x9fd8ff, 0.35); fill.position.set(-10, 6, -8); scene.add(fill);
  const coldL = [-4.4, 0, 4.4].map(z => { const l = new THREE.PointLight(0x5ccfe6, 0.7, 7); l.position.set(0, 1.2, z); scene.add(l); return l; });
  const hotL = P.POD_Z.map(z => { const l = new THREE.PointLight(0xff6a3d, 0.5, 6); l.position.set(0, 1.3, z); scene.add(l); return l; });
  const alarmL = new THREE.PointLight(0xff2a1a, 0, 22); alarmL.position.set(0, 3.6, 0); scene.add(alarmL);

  // building: raised floor, tile grid, translucent walls, frame
  box(17.2, 0.1, 12, std(0x26343b, { roughness: 0.35, metalness: 0.45 }), 0, -0.05, 0);
  const grid = new THREE.GridHelper(16.8, 28, 0x3d5b66, 0x2a3e46); grid.position.y = 0.004; scene.add(grid);
  box(17.2, 3.6, 0.1, std(0x1d2a30, { transparent: true, opacity: 0.55 }), 0, 1.8, -6);
  box(0.1, 3.6, 12, std(0x1d2a30, { transparent: true, opacity: 0.4 }), -8.6, 1.8, 0);
  const shell = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(17.2, 3.6, 12)), new THREE.LineBasicMaterial({ color: 0x3fb6d6, transparent: true, opacity: 0.5 }));
  shell.position.set(0, 1.8, 0); scene.add(shell);
  // ceiling return plenum frame and cable trays over each row
  const trayMat = std(0x8d9ca2, { metalness: 0.7, roughness: 0.3 });
  P.ROW_Z.forEach(z => { box(7.4, 0.05, 0.32, trayMat, 0, 2.55, z); [-3.6, 0, 3.6].forEach(x => box(0.03, 0.5, 0.03, trayMat, x, 2.8, z)); });

  // perforated floor tiles, one per cold zone, colored by the zone's air
  const tileMat = new THREE.MeshBasicMaterial({ map: A.grille, transparent: true, opacity: 0.75, blending: THREE.AdditiveBlending, depthWrite: false });
  const tiles = new THREE.InstancedMesh(A.plane, tileMat, P.ROWS * P.SEGS);
  for (let r = 0; r < P.ROWS; r++) for (let s = 0; s < P.SEGS; s++) {
    const half = r === 1 || r === 2, z = COLD_AISLE_Z[r] + (r === 1 ? -0.23 : r === 2 ? 0.23 : 0);
    Q.setFromAxisAngle(V(1, 0, 0), -Math.PI / 2); P3.set(P.segX(s), 0.012, z); S3.set(1.1, half ? 0.42 : 0.86, 1);
    tiles.setMatrixAt(r * P.SEGS + s, M4.compose(P3, Q, S3)); tiles.setColorAt(r * P.SEGS + s, tmp.set(0x5ccfe6));
  }
  scene.add(tiles);

  // racks: bodies, fronts colored by inlet, rear doors, LEDs, load columns
  const bodies = new THREE.InstancedMesh(A.rackBody, std(0x39444b, { metalness: 0.65, roughness: 0.32 }), P.RACKS);
  const faces = new THREE.InstancedMesh(A.rackFace, new THREE.MeshBasicMaterial({ map: A.face }), P.RACKS);
  const rears = new THREE.InstancedMesh(A.rackFace, new THREE.MeshBasicMaterial({ map: A.grille, transparent: true, opacity: 0.9 }), P.RACKS);
  const cols = new THREE.InstancedMesh(A.unit, new THREE.MeshBasicMaterial({ transparent: true, opacity: 0.4, blending: THREE.AdditiveBlending, depthWrite: false }), P.RACKS);
  const rackXZ = [];
  for (let r = 0; r < P.ROWS; r++) for (let j = 0; j < P.RACKS_PER_ROW; j++) {
    const i = r * P.RACKS_PER_ROW + j, x = P.rackX(j), z = P.ROW_Z[r], f = FACE[r];
    rackXZ.push([x, z, f]);
    bodies.setMatrixAt(i, M4.compose(P3.set(x, 1.0, z), Q.identity(), S3.set(1, 1, 1)));
    Q.setFromAxisAngle(V(0, 1, 0), f > 0 ? 0 : Math.PI);
    faces.setMatrixAt(i, M4.compose(P3.set(x, 1.0, z + f * 0.506), Q, S3.set(1, 1, 1)));
    Q.setFromAxisAngle(V(0, 1, 0), f > 0 ? Math.PI : 0);
    rears.setMatrixAt(i, M4.compose(P3.set(x, 1.0, z - f * 0.506), Q, S3.set(1, 1, 1)));
    faces.setColorAt(i, tmp.set(0x2f8cff)); rears.setColorAt(i, tmp.set(0x553322)); cols.setColorAt(i, tmp.set(0x5ccfe6));
    cols.setMatrixAt(i, M4.compose(P3.set(x, 2.9, z), Q.identity(), S3.set(0.3, 0.3, 0.3)));
  }
  [bodies, faces, rears, cols].forEach(m => { m.instanceMatrix.needsUpdate = true; scene.add(m); });
  faces.userData.type = 'rack'; bodies.userData.type = 'rack';

  const nLed = P.RACKS * quality.leds, ledPos = new Float32Array(nLed * 3), ledCol = new Float32Array(nLed * 3);
  for (let i = 0; i < P.RACKS; i++) for (let k = 0; k < quality.leds; k++) {
    const [x, z, f] = rackXZ[i], n = (i * quality.leds + k) * 3;
    ledPos[n] = x - 0.19 + ((i * 7 + k * 3) % 5) * 0.012; ledPos[n + 1] = 0.25 + k * (1.55 / quality.leds); ledPos[n + 2] = z + f * 0.52;
  }
  const ledG = new THREE.BufferGeometry(); ledG.setAttribute('position', new THREE.BufferAttribute(ledPos, 3)); ledG.setAttribute('color', new THREE.BufferAttribute(ledCol, 3));
  scene.add(new THREE.Points(ledG, new THREE.PointsMaterial({ size: 0.06, vertexColors: true, map: A.dot, transparent: true, blending: THREE.AdditiveBlending, depthWrite: false })));

  // hot aisle containment: glass roof, framed end doors (the breached end's door swings open), inner glow
  const glass = std(0xe6f2f5, { transparent: true, opacity: 0.16, metalness: 0.9, roughness: 0.08 });
  const frameMat = new THREE.LineBasicMaterial({ color: 0xa9c6cf, transparent: true, opacity: 0.6 });
  const doors = [];
  P.POD_Z.forEach((z, p) => {
    box(7.4, 0.04, 1.2, glass, 0, 2.06, z);
    const fr = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(7.44, 2.06, 1.2)), frameMat); fr.position.set(0, 1.03, z); scene.add(fr);
    for (const end of ['west', 'east']) {
      const sx = end === 'east' ? 1 : -1, hinge = new THREE.Group(); hinge.position.set(sx * 3.72, 0, z - 0.6); scene.add(hinge);
      const d = new THREE.Mesh(A.unit, glass); d.scale.set(0.04, 2.0, 1.2); d.position.set(0, 1.0, 0.6); hinge.add(d);
      const de = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(0.04, 2.0, 1.2)), frameMat); de.position.copy(d.position); hinge.add(de);
      doors.push({ pod: p, end, hinge, sx, open: 0 });
    }
  });
  const breachMat = new THREE.MeshBasicMaterial({ color: 0xff5a36, transparent: true, opacity: 0, blending: THREE.AdditiveBlending, depthWrite: false, side: THREE.DoubleSide });
  const breachGlow = P.POD_Z.map(z => { const m = add(A.plane, breachMat.clone(), 3.74, 1.0, z, 1.2, 2.0, 1); m.rotation.y = Math.PI / 2; return m; });
  const glowMat = new THREE.MeshBasicMaterial({ transparent: true, opacity: 0.35, blending: THREE.AdditiveBlending, depthWrite: false, side: THREE.DoubleSide });
  const glow = new THREE.InstancedMesh(A.plane, glowMat, 2 * P.SEGS);
  for (let p = 0; p < 2; p++) for (let s = 0; s < P.SEGS; s++) {
    glow.setMatrixAt(p * P.SEGS + s, M4.compose(P3.set(P.segX(s), 1.0, P.POD_Z[p]), Q.identity(), S3.set(1.18, 1.9, 1)));
    glow.setColorAt(p * P.SEGS + s, tmp.set(0xff5a36));
  }
  scene.add(glow);

  // CRAH units: cabinet, return grille on top, supply grille toward the hall, fan, status lamp
  const crahs = P.CRAH_POS.map(([x, z], k) => {
    const cab = box(0.9, 2.1, 1.6, std(0xd3dde1, { roughness: 0.4, metalness: 0.25 }), x, 1.05, z);
    cab.userData = { type: 'crah', i: k };
    box(0.92, 0.05, 1.62, std(0x5b6a71, { metalness: 0.7 }), x, 2.12, z);
    const gm = new THREE.MeshBasicMaterial({ map: A.grille, color: 0x5ccfe6 });
    const g = add(A.plane, gm, x + (x < 0 ? 0.452 : -0.452), 0.72, z, 1.3, 1.1, 1); g.rotation.y = x < 0 ? Math.PI / 2 : -Math.PI / 2;
    const panel = add(A.plane, new THREE.MeshBasicMaterial({ color: 0x0e1a20 }), x + (x < 0 ? 0.452 : -0.452), 1.62, z + 0.42, 0.28, 0.2, 1); panel.rotation.y = g.rotation.y;
    const fan = new THREE.Group(); fan.position.set(x, 2.2, z); scene.add(fan);
    fan.add(new THREE.Mesh(A.fanDisc, std(0x1b2429))); const bl = new THREE.Mesh(A.blade, std(0x9aa9af)); bl.position.y = 0.05; fan.add(bl);
    const bl2 = bl.clone(); bl2.rotation.y = Math.PI / 2; fan.add(bl2);
    const lm = new THREE.MeshBasicMaterial({ color: 0x46d39a }); add(A.lamp, lm, x + (x < 0 ? 0.47 : -0.47), 1.9, z - 0.5);
    return { cab, gm, fan, lm, spin: 0 };
  });

  // chiller yard: skid, chillers with condenser coils and fan stacks, control panel and lamp
  box(3.2, 0.14, 10.4, std(0x34444b, { roughness: 0.7 }), 10.2, 0.07, 0);
  const chillers = CH_Z.map((z, k) => {
    const body = box(1.9, 1.2, 1.5, std(0xb5c5cb, { roughness: 0.35, metalness: 0.35 }), 10.2, 0.75, z);
    body.userData = { type: 'chiller', i: k };
    [-1, 1].forEach(sz => { const c = add(A.plane, new THREE.MeshStandardMaterial({ map: A.coil, roughness: 0.6, metalness: 0.4 }), 10.2, 0.78, z + sz * 0.752, 1.7, 0.9, 1); c.rotation.y = sz > 0 ? 0 : Math.PI; });
    const fans = [-0.4, 0.4].map(dz => { add(A.shroud, std(0x1e272c, { side: THREE.DoubleSide }), 10.2, 1.45, z + dz);
      const f = new THREE.Group(); f.position.set(10.2, 1.43, z + dz); scene.add(f);
      const b = new THREE.Mesh(A.blade, std(0x56656b)); f.add(b); const b2 = b.clone(); b2.rotation.y = Math.PI / 2; f.add(b2); return f; });
    box(0.25, 0.5, 0.4, std(0x22313a), 9.15, 0.65, z);
    const lm = new THREE.MeshBasicMaterial({ color: 0x46d39a }); add(A.lamp, lm, 9.02, 0.85, z);
    return { body, fans, lm };
  });
  // pumps and headers
  [-4.6, 4.6].forEach(z => { box(0.7, 0.5, 0.5, std(0x2f6fb8, { metalness: 0.5 }), 8.4, 0.3, z); add(new THREE.CylinderGeometry(0.16, 0.16, 0.5, 16), std(0x8a979c, { metalness: 0.8 }), 8.4, 0.7, z); });

  // piping: supply (blue) and return (orange) from the chiller yard to every CRAH, with flow beads
  const supMat = std(0x2b74d6, { roughness: 0.25, metalness: 0.6 }), retMat = std(0xd25a28, { roughness: 0.25, metalness: 0.6 });
  const pipeGeo = new THREE.CylinderGeometry(0.075, 0.075, 1, 12);
  const pipe = (a, b, mat) => { const v = new THREE.Vector3().subVectors(b, a), m = new THREE.Mesh(pipeGeo, mat); m.scale.y = v.length();
    m.position.copy(a).addScaledVector(v, 0.5); m.quaternion.setFromUnitVectors(V(0, 1, 0), v.normalize()); scene.add(m); };
  const poly = p => { const L = [0]; for (let i = 1; i < p.length; i++) L.push(L[i - 1] + p[i].distanceTo(p[i - 1])); return { p, L }; };
  const along = (Pp, u, out) => { const d = u * Pp.L[Pp.L.length - 1]; let i = 1; while (i < Pp.L.length - 1 && Pp.L[i] < d) i++;
    const t = (d - Pp.L[i - 1]) / Math.max(Pp.L[i] - Pp.L[i - 1], 1e-6); return out.lerpVectors(Pp.p[i - 1], Pp.p[i], t); };
  const paths = [];
  P.CRAH_POS.forEach(([x, z]) => {
    const s = [V(10.2, 1.3, z < 0 ? -3 : 3), V(10.2, 3.0, z < 0 ? -3 : 3), V(10.2, 3.0, -5.2), V(x, 3.0, -5.2), V(x, 3.0, z), V(x, 2.14, z)];
    const r = [V(x + 0.25, 2.14, z), V(x + 0.25, 3.25, z), V(x + 0.25, 3.25, -5.45), V(10.5, 3.25, -5.45), V(10.5, 3.25, 0), V(10.5, 1.3, 0)];
    [[s, 0], [r, 1]].forEach(([pts, k]) => { for (let i = 0; i < pts.length - 1; i++) pipe(pts[i], pts[i + 1], k ? retMat : supMat);
      const Pp = poly(pts); Pp.k = k; Pp.u = (x + z + k) * 0.137 % 1; Pp.b0 = paths.length * quality.beads;
      paths.push(Pp); });
  });
  // the flow beads of every pipe run, one point cloud
  const NB = paths.length * quality.beads, bPos = new Float32Array(NB * 3), bCol = new Float32Array(NB * 3);
  paths.forEach(Pp => { for (let j = 0; j < quality.beads; j++) { const n = (Pp.b0 + j) * 3; bCol[n] = Pp.k ? 1.6 : 0.6; bCol[n + 1] = Pp.k ? 0.7 : 1.2; bCol[n + 2] = Pp.k ? 0.35 : 1.6; } });
  const bG = new THREE.BufferGeometry(); bG.setAttribute('position', new THREE.BufferAttribute(bPos, 3)); bG.setAttribute('color', new THREE.BufferAttribute(bCol, 3));
  scene.add(new THREE.Points(bG, new THREE.PointsMaterial({ size: 0.16, vertexColors: true, map: A.dot, transparent: true, blending: THREE.AdditiveBlending, depthWrite: false })));

  // airflow: tile, rack, hot aisle, ceiling, CRAH, under the floor, back
  const NA = quality.particles, air = [], aPos = new Float32Array(NA * 3), aCol = new Float32Array(NA * 3);
  let seed = 7; const rnd = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
  for (let n = 0; n < NA; n++) {
    const ri = n % P.RACKS, [x, z, f] = rackXZ[ri], y = 0.25 + rnd() * 1.55, jx = x + (rnd() - 0.5) * 0.4;
    let ck = 0, best = Infinity; P.CRAH_POS.forEach(([cx, cz], k) => { const d = (cx - jx) * (cx - jx) + (cz - z) * (cz - z); if (d < best) { best = d; ck = k; } });
    const [cx, cz] = P.CRAH_POS[ck];
    const p = [V(jx, -0.2, z + f * 0.95), V(jx, 0.05, z + f * 0.95), V(jx, y, z + f * 0.75), V(jx, y, z + f * 0.5), V(jx, y, z - f * 0.5), V(jx, 1.95, z - f * 1.05),
      V(jx, 2.6, z - f * 1.05), V(cx + (cx < 0 ? 0.3 : -0.3), 2.6, cz), V(cx, 2.1, cz), V(cx, -0.2, cz), V(jx, -0.2, z + f * 0.95)];
    const Pp = poly(p); Pp.ri = ri; Pp.ck = ck; Pp.u = rnd(); Pp.sp = 0.85 + rnd() * 0.4;
    Pp.hotAt = Pp.L[4] / Pp.L[Pp.L.length - 1]; Pp.backAt = Pp.L[8] / Pp.L[Pp.L.length - 1]; air.push(Pp);
  }
  const aG = new THREE.BufferGeometry(); aG.setAttribute('position', new THREE.BufferAttribute(aPos, 3)); aG.setAttribute('color', new THREE.BufferAttribute(aCol, 3));
  scene.add(new THREE.Points(aG, new THREE.PointsMaterial({ size: 0.1, vertexColors: true, map: A.dot, transparent: true, blending: THREE.AdditiveBlending, depthWrite: false })));

  // selection outline
  const sel = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(1, 1, 1)), new THREE.LineBasicMaterial({ color: 0xffffff }));
  sel.visible = false; scene.add(sel);

  const av = V(0, 0, 0);
  let ledTick = 0;
  function update(sim, dt, now) {
    const inl = sim.inlet, it = sim.itKw;
    for (let i = 0; i < P.RACKS; i++) {
      faces.setColorAt(i, tempColor(THREE, inl[i], tmp));
      const h = Math.max(0.08, Math.min(2.6, it[i] * 0.045));
      cols.setMatrixAt(i, M4.compose(P3.set(rackXZ[i][0], 2.62 + h / 2, rackXZ[i][1]), Q.identity(), S3.set(0.3, h, 0.3)));
      cols.setColorAt(i, tmp);
      const r = Math.floor(i / P.RACKS_PER_ROW), s = Math.floor((i % P.RACKS_PER_ROW) / 2);
      rears.setColorAt(i, tempColor(THREE, sim.hot[P.podOfRow(r) * P.SEGS + s] - 11, tmp).multiplyScalar(0.8));
    }
    faces.instanceColor.needsUpdate = true; cols.instanceColor.needsUpdate = true; cols.instanceMatrix.needsUpdate = true; rears.instanceColor.needsUpdate = true;
    for (let z = 0; z < P.ROWS * P.SEGS; z++) tiles.setColorAt(z, tempColor(THREE, sim.cold[z] + P.ROW_APPROACH_C[Math.floor(z / P.SEGS)], tmp));
    tiles.instanceColor.needsUpdate = true;
    let hotMax = 0;
    for (let h = 0; h < 2 * P.SEGS; h++) { glow.setColorAt(h, tempColor(THREE, sim.hot[h] - 11, tmp)); hotMax = Math.max(hotMax, sim.hot[h]); }
    glow.instanceColor.needsUpdate = true;
    hotL.forEach((l, p) => { let m = 0; for (let s = 0; s < P.SEGS; s++) m = Math.max(m, sim.hot[p * P.SEGS + s]); l.intensity = Math.max(0.2, Math.min(1.6, (m - 30) / 8)); });
    // LEDs flicker; a rack over the limit shows amber
    if ((ledTick += dt) > 0.12) { ledTick = 0; const c = ledG.attributes.color;
      for (let n = 0; n < c.count; n++) { if (((n * 2654435761 + Math.floor(now / 120)) >>> 0) % 9 !== 0) continue;
        const i = Math.floor(n / quality.leds), on = ((n + Math.floor(now / 300)) % 4) !== 0, hot = inl[i] > P.INLET_LIMIT_C;
        if (!on) c.setXYZ(n, 0.05, 0.05, 0.05); else if (hot) c.setXYZ(n, 1.6, 0.7, 0.15); else if (n % 3) c.setXYZ(n, 0.3, 1.6, 0.8); else c.setXYZ(n, 0.4, 1.1, 1.6); }
      c.needsUpdate = true; }
    // containment doors: the breached end opens
    const breach = sim.active.filter(f => f.kind === 'containment_breach');
    doors.forEach(d => { const open = breach.some(f => f.params.pod === d.pod && (f.params.end || 'east') === d.end) ? 1 : 0;
      d.open += (open - d.open) * Math.min(1, dt * 2); d.hinge.rotation.y = -d.sx * 1.3 * d.open; });
    breachGlow.forEach((m, p) => { const on = breach.some(f => f.params.pod === p); m.material.opacity = on ? 0.25 + 0.15 * Math.sin(now / 200) : 0;
      const east = !breach.some(f => f.params.pod === p && f.params.end === 'west'); m.position.x = east ? 3.74 : -3.74; });
    // CRAHs
    let fanSum = 0, running = 0;
    sim.crah.forEach((c, k) => { const u = crahs[k];
      const st = c.status; u.lm.color.set(st === 'run' ? 0x46d39a : st === 'off' ? 0xffb347 : 0xff3b2a);
      if (st !== 'run') u.lm.color.multiplyScalar(0.45 + 0.55 * Math.abs(Math.sin(now / 200)));
      u.gm.color.copy(st === 'run' ? tempColor(THREE, c.supply, tmp2) : tmp2.set(0x1a2226));
      u.fan.rotation.y += dt * 18 * (st === 'run' ? c.fan : 0); if (st === 'run') { fanSum += c.fan; running++; } });
    const fanAvg = running ? fanSum / running : 0;
    tempColor(THREE, sim.cold.reduce((a, b) => a + b, 0) / sim.cold.length + 5, tmp2);
    coldL.forEach(l => { l.color.copy(tmp2); l.intensity = 0.25 + 0.7 * fanAvg; });
    // chillers and the plant flow
    sim.ch.forEach((c, k) => { const u = chillers[k], on = c.state === 'run';
      u.lm.color.set(on ? 0x46d39a : c.state === 'standby' ? 0x7e8c91 : c.state === 'starting' ? 0xffb347 : 0xff3b2a);
      if (c.state === 'tripped' || c.state === 'failed') u.lm.color.multiplyScalar(0.4 + 0.6 * Math.abs(Math.sin(now / 180)));
      u.fans.forEach(f => { f.rotation.y += dt * (on ? 16 : c.state === 'starting' ? 6 : 0); }); });
    const flow = Math.max(0, sim.capW / P.RATED_W);
    const bp = bG.attributes.position, bc = bG.attributes.color, chwC = tempColor(THREE, sim.chw + 11, tmp2);
    paths.forEach(Pp => { Pp.u = (Pp.u + dt * 0.06 * (0.2 + flow)) % 1;
      for (let j = 0; j < quality.beads; j++) { along(Pp, (Pp.u + j / quality.beads) % 1, av); bp.setXYZ(Pp.b0 + j, av.x, av.y, av.z); if (!Pp.k) bc.setXYZ(Pp.b0 + j, chwC.r * 1.4, chwC.g * 1.4, chwC.b * 1.4); } });
    bp.needsUpdate = true; bc.needsUpdate = true;
    // airflow particles
    const pa = aG.attributes.position, ca = aG.attributes.color, sp = (0.03 + 0.06 * fanAvg) * dt;
    for (let n = 0; n < NA; n++) { const Pp = air[n]; Pp.u = (Pp.u + sp * Pp.sp) % 1; along(Pp, Pp.u, av); pa.setXYZ(n, av.x, av.y, av.z);
      let c; if (Pp.u < Pp.hotAt) c = tempColor(THREE, inl[Pp.ri], tmp); else if (Pp.u < Pp.backAt) c = tempColor(THREE, inl[Pp.ri] + 9, tmp); else c = tempColor(THREE, inl[Pp.ri] + 5, tmp).multiplyScalar(0.55);
      const fade = av.y < 0 ? 0 : sim.crah[Pp.ck].status === 'run' ? 1.4 : 0.35; ca.setXYZ(n, c.r * fade, c.g * fade, c.b * fade); }
    pa.needsUpdate = true; ca.needsUpdate = true;
    // alarm light; the hall dims on a utility outage
    const alarmed = sim.alarms.length > 0;
    alarmL.intensity = alarmed ? 0.6 + 0.6 * Math.sin(now / 260) : 0;
    hemi.intensity = sim.utility === 'outage' ? 0.45 : 1.15;
  }

  function select(item) {
    if (!item) { sel.visible = false; return; }
    sel.visible = true;
    if (item.type === 'rack') { const [x, z] = rackXZ[item.i]; sel.position.set(x, 1.0, z); sel.scale.set(0.62, 2.08, 1.08); }
    else if (item.type === 'crah') { const [x, z] = P.CRAH_POS[item.i]; sel.position.set(x, 1.1, z); sel.scale.set(1.0, 2.3, 1.7); }
    else { sel.position.set(10.2, 0.8, CH_Z[item.i]); sel.scale.set(2.0, 1.5, 1.6); }
  }

  const pickables = [faces, bodies, ...crahs.map(c => c.cab), ...chillers.map(c => c.body)];
  function pick(raycaster) {
    const hit = raycaster.intersectObjects(pickables, false)[0];
    if (!hit) return null;
    const u = hit.object.userData;
    if (u.type === 'rack') return { type: 'rack', i: hit.instanceId };
    return { type: u.type, i: u.i };
  }

  // the hall's extent for the camera fit: every fixed mesh and outline (instanced racks sit inside the shell),
  // and the tallest IT power column above the racks
  const ext = new THREE.Box3(), part = new THREE.Box3();
  scene.updateMatrixWorld(true);
  scene.traverse(o => {
    if (o === sel || o.isPoints || o.isInstancedMesh || !(o.isMesh || o.isLineSegments) || !o.geometry) return;
    if (!o.geometry.boundingBox) o.geometry.computeBoundingBox();
    part.copy(o.geometry.boundingBox).applyMatrix4(o.matrixWorld); ext.union(part);
  });
  ext.max.y = Math.max(ext.max.y, 2.62 + 2.6);
  const bounds = { min: [ext.min.x, ext.min.y, ext.min.z], max: [ext.max.x, ext.max.y, ext.max.z] };
  return { scene, update, pick, select, bounds };
}
