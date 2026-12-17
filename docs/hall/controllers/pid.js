// PID on the supply air temperature: a supply air reset loop. The setpoint is moved by a PI loop (velocity
// form, so it does not wind up against the envelope's rate limit) to hold the hottest rack inlet at a target,
// 25.0 C, 2.0 C under the limit; the derivative acts on the measurement. CRAH fans follow the hottest inlet:
// 70 percent when it is 1.0 C or more under the target, 15 points more for each C above that, and 100 percent
// on any plant or CRAH alarm.

export class PidLoop {
  constructor({ kp = 0.5, ti = 300, td = 0, lo = 15, hi = 21.6 } = {}) {
    Object.assign(this, { kp, ti, td, lo, hi });
    this.reset();
  }

  reset() { this.e1 = null; this.pv1 = null; this.pv2 = null; }

  // target and pv in C; applied: the setpoint in force; dt in seconds. Returns the next setpoint.
  update(target, pv, applied, dt) {
    const e = target - pv;
    let du = this.kp * dt / this.ti * e;
    if (this.e1 !== null) du += this.kp * (e - this.e1);
    if (this.td > 0 && this.pv2 !== null) du -= this.kp * this.td / dt * (pv - 2 * this.pv1 + this.pv2);
    this.pv2 = this.pv1; this.pv1 = pv; this.e1 = e;
    const u = applied + du;
    return u < this.lo ? this.lo : u > this.hi ? this.hi : u;
  }
}

export function fanFollow(pv, target, alarmed) {
  if (alarmed) return 100;
  const f = 70 + 15 * (pv - (target - 1));
  return f < 70 ? 70 : f > 100 ? 100 : Math.round(f);
}

export const PID_TARGET_C = 25.0;

export function pid() {
  const loop = new PidLoop();
  return {
    id: 'pid', label: 'PID', kind: 'live', tickS: 60,
    describe: 'PI supply air reset holding the hottest rack inlet at 25.0 C; fans follow the hottest inlet.',
    reset() { loop.reset(); },
    decide(obs) {
      const alarmed = obs.alarms.some(a => !a.startsWith('rack inlet over'));
      const sp = loop.update(PID_TARGET_C, obs.max_inlet_c, obs.setpoint_c, 60);
      const fan = fanFollow(obs.max_inlet_c, PID_TARGET_C, alarmed);
      return { reason: 'PID: hottest inlet ' + obs.max_inlet_c + ' C, target ' + PID_TARGET_C + ' C', supply_air_setpoint_c: Math.round(sp * 100) / 100, crah_fan_pct: fan };
    },
  };
}
