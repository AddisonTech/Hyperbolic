// Rule based: the existing Hyperbolic baseline. The Python data hall testbed's baseline holds SustainDC's
// supply air setpoint at 18.0 C all month (hyperbolic/hall_run.py, FixedSetpointBaseline), and the page's
// illustrative baseline runs the CRAH fans at 100 percent. Here it passes the same envelope as every lane, so
// when a rack inlet is over 27.0 C the envelope sets 15.0 C until it is not.

export function ruleBased() {
  return {
    id: 'rule', label: 'Rule based', kind: 'live', tickS: 60,
    describe: 'Supply air held at 18.0 C and CRAH fans at 100 percent, the Hyperbolic baseline.',
    reset() {},
    decide() { return { reason: 'baseline: 18.0 C supply air, fans at 100 percent', supply_air_setpoint_c: 18.0, crah_fan_pct: 100 }; },
  };
}
