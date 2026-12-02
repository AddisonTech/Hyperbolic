"""Safety envelope for the data hall testbed: every setpoint the supervisor asks for is checked in
plain Python before it reaches the simulator.

The supervisor asks for one value an hour, the CRAC supply air setpoint in C, or null to keep the
current one. The checks run in this order:
  1. schema: the reply must be one JSON object with a reason and a finite number or null
     (Pydantic, strict). An invalid or missing reply, or an hour skipped for budget, gets the
     baseline setpoint (18.0 C), as every Hyperbolic fallback uses the baseline action.
  2. range: SustainDC's setpoint range, 15.0 to 21.6 C.
  3. rate: at most max_change_c_per_hour from the current setpoint (SustainDC moves 1 C per 15
     minutes, so 4 C an hour).
  4. rack inlet limit (ASHRAE recommended maximum, 27.0 C, 80.6 F): the hottest rack's inlet is the
     supply air plus its approach (at most max_approach_c). A setpoint whose inlet would pass the
     limit is lowered to the highest setpoint that keeps it. And when the supply air is already
     above what the limit allows (the plant cannot remove the heat, so the air has warmed past the
     setpoint), the setpoint goes to the minimum for maximum cooling, whatever the rate limit, since
     that is the safe direction. Neither can create capacity the plant does not have: an inlet over
     the limit during a capacity loss is counted against the run, not hidden.
Every clamp and fallback is returned with its rule and reason so the runner logs it.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import district as dc

SETPOINT_FIELD = "supply_air_setpoint_c"


class HallReply(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    reason: str = Field(min_length=1, max_length=dc.REASON_MAX_CHARS)
    supply_air_setpoint_c: float | None


def reply_json_schema() -> dict:
    """Structured output schema; mirrors HallReply."""
    return {
        "type": "object",
        "properties": {
            "reason": {"type": "string"},
            SETPOINT_FIELD: {"anyOf": [{"type": "number"}, {"type": "null"}]},
        },
        "required": ["reason", SETPOINT_FIELD],
        "additionalProperties": False,
    }


def parse_reply(text: str | None) -> tuple[dict | None, str | None]:
    """({"reason", "setpoint"}, None), or (None, why the reply was rejected)."""
    if text is None or not text.strip():
        return None, "empty or missing reply"
    try:
        data = json.loads(text)
    except ValueError as exc:
        return None, f"reply is not valid JSON: {exc.msg}"
    if not isinstance(data, dict):
        return None, "reply is not a JSON object"
    v = data.get(SETPOINT_FIELD)
    if isinstance(v, int) and not isinstance(v, bool):
        data = {**data, SETPOINT_FIELD: float(v)}
    try:
        r = HallReply.model_validate(data)
    except ValidationError as exc:
        first = exc.errors()[0]
        loc = ".".join(str(x) for x in first["loc"])
        return None, f"reply failed schema at {loc or 'root'}: {first['msg']} ({exc.error_count()} error(s))"
    return {"reason": r.reason, "setpoint": r.supply_air_setpoint_c}, None


@dataclass(frozen=True)
class HallEnvelopeConfig:
    setpoint_min_c: float = 15.0
    setpoint_max_c: float = 21.6
    max_change_c_per_hour: float = 4.0
    inlet_limit_c: float = 27.0
    max_approach_c: float = 5.3
    baseline_setpoint_c: float = 18.0

    def as_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_manifest(cls, data: dict) -> "HallEnvelopeConfig":
        return cls(**{k: float(v) for k, v in data.items() if k in cls.__dataclass_fields__})


@dataclass
class HallClamp:
    rule: str
    asked_c: float
    set_c: float
    why: str

    def as_dict(self) -> dict:
        return {"rule": self.rule, "asked_c": round(self.asked_c, 4), "set_c": round(self.set_c, 4), "why": self.why}


@dataclass
class HallDecision:
    reason: str
    requested_c: float | None  # what the supervisor asked for (None: keep the current setpoint)
    setpoint_c: float  # what reached the simulator
    clamps: list[HallClamp] = field(default_factory=list)
    fallback: str | None = None

    @property
    def status(self) -> str:
        if self.fallback:
            return "fallback"
        return "clamped" if self.clamps else "ok"

    def as_dict(self) -> dict:
        return {
            "reason": self.reason,
            "requested_c": None if self.requested_c is None else round(self.requested_c, 4),
            "setpoint_c": round(self.setpoint_c, 4),
            "status": self.status,
            "clamps": [c.as_dict() for c in self.clamps],
            "fallback": self.fallback,
        }


class HallEnvelope:
    def __init__(self, config: HallEnvelopeConfig | None = None) -> None:
        self.config = config or HallEnvelopeConfig()

    def _limits(self, value: float, current: float, supply: float, clamps: list[HallClamp]) -> float:
        c = self.config
        if not math.isfinite(value):
            value = c.baseline_setpoint_c
        lo, hi = c.setpoint_min_c, c.setpoint_max_c
        if value < lo or value > hi:
            v = min(hi, max(lo, value))
            clamps.append(HallClamp("range", value, v, f"outside {lo:g} to {hi:g} C"))
            value = v
        step = c.max_change_c_per_hour
        if abs(value - current) > step + 1e-9:
            v = current + math.copysign(step, value - current)
            v = min(hi, max(lo, v))
            clamps.append(HallClamp("rate", value, v, f"more than {step:g} C from the current {current:g} C"))
            value = v
        top = c.inlet_limit_c - c.max_approach_c
        if value > top + 1e-9:
            clamps.append(HallClamp("inlet_limit", value, top,
                                    f"a rack inlet would pass {c.inlet_limit_c:g} C"))
            value = top
        if supply + c.max_approach_c > c.inlet_limit_c + 1e-9 and value > lo + 1e-9:
            clamps.append(HallClamp("inlet_limit", value, lo,
                                    f"supply air {supply:.2f} C puts a rack inlet over {c.inlet_limit_c:g} C: "
                                    f"cooling at the minimum setpoint"))
            value = lo
        return round(value, 4)

    def apply(self, proposal: dict | None, current_c: float, supply_c: float,
              invalid_reason: str | None = None) -> HallDecision:
        """proposal: parse_reply's result. current_c: the setpoint in force; supply_c: the supply air now."""
        if proposal is None:
            return self.fallback(current_c, supply_c, invalid_reason or "no reply")
        asked = proposal["setpoint"]
        clamps: list[HallClamp] = []
        value = self._limits(current_c if asked is None else float(asked), current_c, supply_c, clamps)
        return HallDecision(proposal["reason"], asked, value, clamps)

    def fallback(self, current_c: float, supply_c: float, why: str) -> HallDecision:
        clamps: list[HallClamp] = []
        value = self._limits(self.config.baseline_setpoint_c, current_c, supply_c, clamps)
        return HallDecision(f"fallback: {why}", None, value, clamps, fallback=why)
