"""The one declared diagnostic run (lane3_design.md, h). It is not a lane and is never counted as one.

Lane 3 as it is frozen: its fitted models, error sizes, settings and safeguards, through the same optimizer. Only what
it is told about the hours ahead is replaced: the real weather, other load, solar, setpoints and targets in place of
the forecasts and estimates. It shows how much of the gap between lanes 3 and 5 is knowing the future and how much is
knowing the homes. It is run once, and it touches no setting and no gate.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np

from harness import DIAGNOSTIC
from lane3 import LAGS, Lane3, Temperature, expected_error
from mpc import View


class RealFuture(Lane3):
    lane = DIAGNOSTIC

    def start(self, info) -> None:
        self.future = info.lane_5_information
        if self.future is None or self.future.models is not None:
            raise ValueError("the diagnostic run is given the real future and no home models")
        super().start(info)

    def view(self, shown) -> View:
        guessed, now, m, f = super().view(shown), shown.step, self.models, self.future
        hours = len(guessed.target)
        ahead = slice(now + 1, now + 1 + hours)
        past = [max(now - back, 0) for back in range(LAGS - 2, -1, -1)]
        outdoor, sun = f.outdoor[ahead].astype(float), f.sun[ahead].astype(float)
        fixed = (m.weather_part(np.append(self.outdoor[past], outdoor), np.append(self.sun[past], sun))
                 + expected_error(self.errors, now, hours))
        warm_up = guessed.warm_up_heat.copy()
        real = f.warm_up_electricity[:, ahead]
        warm_up[:, :real.shape[1]] = real
        return replace(guessed, other=f.other[:, ahead].copy(), solar=f.solar[:, ahead].copy(),
                       setpoint=f.setpoint[:, ahead].copy(), target=f.target[ahead].copy(),
                       released=np.ones(hours, bool), cop=m.cop_at(outdoor), warm_up_heat=warm_up,
                       temperature=Temperature(m, self.indoor, self.heat, fixed, now))
