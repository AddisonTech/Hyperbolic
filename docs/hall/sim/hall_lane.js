// A lane (lane.js) with two additions. Its hall knows the fault kinds in fault_kinds.js. And its controller may
// look at the lane once a step before any decision is made, by having a watch(lane) method; the guard uses it.
// A controller without one, on a scenario with only sim.js's own faults, runs exactly as in a plain lane.

import { Lane } from './lane.js';
import { addFaultKinds } from './fault_kinds.js';

export class HallLane extends Lane {
  constructor(opts) { super(opts); addFaultKinds(this.sim); } // the warm up before time 0 has no faults

  watch() { if (this.controller.watch) this.controller.watch(this); }

  advanceTo(tEnd) {
    while (!this.sim.done && this.sim.t < tEnd) {
      this.watch();
      if (this.due()) this.decideSync();
      this.stepOnce();
    }
  }

  async run() {
    while (!this.sim.done) {
      this.watch();
      if (this.due()) await this.decideAsync();
      this.stepOnce();
    }
    return this;
  }
}
