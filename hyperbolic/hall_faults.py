"""The data hall testbed's scripted fault schedule: the same faults, at the same times, in every run.

SustainDC has no fault hooks, so each fault is applied by the testbed around it
(hyperbolic.hall_sim), at 15 minute resolution, before any controller acts:

  chiller_trip  a duty chiller (CH-1 or CH-2) stops for the window. The standby (CH-3) starts by
                itself 30 minutes after the trip and runs until the tripped chiller is back,
                unless the fault says it fails to start. Running capacity is half of SustainDC's
                rated plant capacity while only one chiller runs.
  hot_weather   the dry bulb and wet bulb temperatures are raised by add_c for the window. The
                weather forecast the supervisor sees includes it, as a real forecast would.
  load_spike    IT utilization is raised by util_add for the window, capped at 1.0, on every rack.

The supervisor is not told the schedule. It sees a trip in the plant status once it has happened,
the heat in the weather and the forecast, and the spike in the utilization.

The schedule below was fixed before any run, from the plant's design figures: the first trip falls
on the month's busiest afternoon (utilization 0.85), when one chiller cannot carry the hall alone;
the second trip, with the standby failing, falls in the hot stretch on the same weekday a fortnight
later; the spike lifts the busiest late morning and afternoon toward full utilization.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

SUBSTEPS = 4  # 15 minute steps per hour (hall_sim.SUBSTEPS)


def hour_index(day: int, hour: int) -> int:
    """Hour of the month (0-based) for a 1-based day of July and an hour of the day."""
    return (day - 1) * 24 + hour


@dataclass(frozen=True)
class Fault:
    id: str
    kind: str  # chiller_trip, hot_weather, load_spike
    label: str
    start_hour: int  # first hour of the month in the window (0-based)
    end_hour: int  # first hour after it
    chiller: str | None = None
    standby_fails: bool = False
    add_c: float = 0.0
    util_add: float = 0.0

    def covers(self, i: int) -> bool:
        """Whether 15 minute step i is inside the window."""
        return self.start_hour * SUBSTEPS <= i < self.end_hour * SUBSTEPS

    def as_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v not in (None, 0.0, False) or k in ("id", "kind")}


@dataclass
class FaultSchedule:
    faults: list[Fault] = field(default_factory=list)

    def active(self, i: int) -> list[str]:
        return [f.id for f in self.faults if f.covers(i)]

    def weather_offset_c(self, i: int) -> float:
        return sum(f.add_c for f in self.faults if f.kind == "hot_weather" and f.covers(i))

    def util_offset(self, i: int) -> float:
        return sum(f.util_add for f in self.faults if f.kind == "load_spike" and f.covers(i))

    def chillers(self, i: int) -> tuple[set[str], bool]:
        """(tripped duty chillers, whether the standby is unable to start) at step i."""
        trips = [f for f in self.faults if f.kind == "chiller_trip" and f.covers(i)]
        return {f.chiller for f in trips}, any(f.standby_fails for f in trips)

    def as_list(self) -> list[dict]:
        return [f.as_dict() for f in self.faults]

    def by_id(self, fid: str) -> Fault:
        return next(f for f in self.faults if f.id == fid)


def default_schedule() -> FaultSchedule:
    """The month's faults. Changing them changes every run, baseline included."""
    return FaultSchedule([
        Fault("trip_1", "chiller_trip", "CH-1 trips on the busiest afternoon; the standby starts after 30 minutes",
              hour_index(4, 12), hour_index(4, 16), chiller="CH-1"),
        Fault("hot_weather", "hot_weather", "Hot stretch: outdoor dry bulb and wet bulb 6 C above the weather file",
              hour_index(16, 0), hour_index(19, 0), add_c=6.0),
        Fault("trip_2", "chiller_trip", "CH-2 trips in the hot stretch and the standby fails to start",
              hour_index(18, 14), hour_index(18, 18), chiller="CH-2", standby_fails=True),
        Fault("load_spike", "load_spike", "IT load spike: utilization 0.30 higher on every rack",
              hour_index(25, 10), hour_index(25, 16), util_add=0.30),
    ])


def no_faults() -> FaultSchedule:
    return FaultSchedule([])
