// A lane (lane.js) whose controller may also look at the lane once a step before any decision is made, by
// having a watch(lane) method. The guard uses it. A controller without one runs exactly as in a plain lane.

import { Lane } from './lane.js';

export class HallLane extends Lane {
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
