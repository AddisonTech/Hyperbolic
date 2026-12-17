// Seeded random numbers with integer arithmetic only (mulberry32), so a seed gives the same sequence in
// every JS engine. gauss() is Irwin-Hall with four uniforms, scaled to unit variance.

const SQRT3 = Math.sqrt(3);

export function rng(seed) {
  let a = (seed >>> 0) ^ 0x9e3779b9;
  return function next() {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function gauss(next) {
  return (next() + next() + next() + next() - 2) * SQRT3;
}
