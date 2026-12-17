// Camera framing for the lane halls: the vertical field of view that keeps a hall's bounding box in frame for
// any cell shape. Plain math on [x, y, z] arrays, so the Node tests check the same code the page runs.
//
// The fit is made at a reference distance along the camera's current orbit direction, then that field of view
// is used at the camera's real distance: orbiting keeps the hall framed in every cell, and zooming still zooms.

const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const norm = a => { const l = Math.hypot(a[0], a[1], a[2]) || 1; return [a[0] / l, a[1] / l, a[2] / l]; };

export const FIT_MARGIN = 1.06; // a little air around the box
export const FOV_MIN = 12, FOV_MAX = 100;

export function boxCorners(min, max) {
  const c = [];
  for (const x of [min[0], max[0]]) for (const y of [min[1], max[1]]) for (const z of [min[2], max[2]]) c.push([x, y, z]);
  return c;
}

// The camera's basis and eye for a view from `dir` (unit, from the target toward the eye) at distance `dist`.
export function viewBasis(target, dir, dist, up = [0, 1, 0]) {
  const zc = norm(dir), xc = norm(cross(up, zc)), yc = cross(zc, xc);
  return { eye: [target[0] + zc[0] * dist, target[1] + zc[1] * dist, target[2] + zc[2] * dist], xc, yc, zc };
}

// Field of view, in degrees, that fits every corner of the box [min, max] at the given aspect (width / height).
export function fitFov({ min, max, pos, target, aspect, dist, up = [0, 1, 0], margin = FIT_MARGIN }) {
  const b = viewBasis(target, sub(pos, target), dist, up);
  let t = 0;
  for (const c of boxCorners(min, max)) {
    const d = sub(c, b.eye), z = -dot(d, b.zc);
    if (z <= 0.05) return FOV_MAX; // the box reaches behind the camera: open up as far as allowed
    const ty = Math.abs(dot(d, b.yc)) / z, tx = Math.abs(dot(d, b.xc)) / (z * aspect);
    if (ty > t) t = ty; if (tx > t) t = tx;
  }
  const fov = 2 * Math.atan(t * margin) * 180 / Math.PI;
  return fov < FOV_MIN ? FOV_MIN : fov > FOV_MAX ? FOV_MAX : fov;
}

// Where a point lands in normalized device coordinates (-1 to 1 is in frame) for a camera at `eye`.
export function projectNdc(p, { target, pos, dist, fov, aspect, up = [0, 1, 0] }) {
  const b = viewBasis(target, sub(pos, target), dist, up), d = sub(p, b.eye), z = -dot(d, b.zc);
  const f = 1 / Math.tan(fov * Math.PI / 360);
  return [dot(d, b.xc) / z * f / aspect, dot(d, b.yc) / z * f, z];
}
