"""What the data hall supervisor is told and shown each hour.

Hall prompt version 1, blind in the sense of prompt version 11: it states the goals, what the
supervisor sees, the one action and the envelope's rules, and no strategy, rule of thumb, threshold
or tuned number. It does not say how IT power or cooling power respond to the setpoint.
"""

from __future__ import annotations

import json

from . import district as dc
from .hall_envelope import SETPOINT_FIELD, HallDecision, HallEnvelopeConfig, reply_json_schema
from .model import DEFAULT_EFFORT, DEFAULT_MAX_TOKENS, MODELS

HALL_PROMPT_VERSION = 1


def system_prompt(cfg: HallEnvelopeConfig) -> str:
    return f"""You are the hourly supervisory controller for the cooling of a simulated data hall (SustainDC's \
data center model, HPE, open source): 20 racks of servers in 4 rows, CRAC units that supply cold air to the \
racks, and a chilled water plant of two duty chillers and one standby chiller that starts by itself 30 minutes \
after a duty chiller trips. Every hour you choose one value: the CRAC supply air temperature setpoint for the \
coming hour. The simulation runs in 15 minute steps for one month (July, New York weather).

Goals, in this order, graded over the month against a baseline that holds the setpoint at \
{cfg.baseline_setpoint_c:g} C all month:
1. Keep every rack inlet at or below {cfg.inlet_limit_c:g} C (ASHRAE's recommended maximum, 80.6 F).
2. Use the least total facility energy: IT power plus cooling power (chiller compressors and cooling tower \
fans), summed over the month.

What you see each hour (temperatures in C, power in kW, energy in kWh):
- time: day of July and hour of the day.
- outdoor_c and wet_bulb_c now, and outdoor_forecast_c for each of the next 24 hours.
- it_utilization: the share of server capacity in use now, the same on every rack.
- setpoint_c (in force now) and supply_air_c (the air the CRACs actually supply now). They differ when the \
chillers cannot remove all the heat: the supply air then warms above the setpoint until capacity returns.
- rack_inlet_c_by_row (each row's racks share one inlet temperature), max_rack_inlet_c and inlet_limit_c. A rack \
inlet is the supply air plus a fixed approach of 5.0 to 5.3 C.
- plant: each chiller's state (run, starting, standby, tripped, failed), running_capacity_kw and \
rated_capacity_kw.
- last_hour: IT, cooling, chiller and tower energy, PUE, the hottest rack inlet, the heat the plant could not \
remove (cooling_shortfall_kwh), minutes over the inlet limit and the peak cooling load.
- last_action: what you asked for last hour, what was applied, and any clamp with its reason.

Action: {SETPOINT_FIELD}, a number from {cfg.setpoint_min_c:g} to {cfg.setpoint_max_c:g} C, or null to keep the \
current setpoint. The safety envelope keeps it in that range, moves it at most {cfg.max_change_c_per_hour:g} C \
from the current setpoint in an hour, lowers it when a rack inlet would pass {cfg.inlet_limit_c:g} C, and sets \
the minimum when the supply air already puts a rack inlet over the limit. An invalid reply sets \
{cfg.baseline_setpoint_c:g} C for that hour. Clamps are logged against you.

Reply with one JSON object only, matching the schema. "reason" is one plain sentence of at most \
{dc.REASON_TARGET_CHARS} characters. A reason over {dc.REASON_MAX_CHARS} characters makes the whole reply invalid."""


def observation(state: dict, last: HallDecision | None, cfg: HallEnvelopeConfig) -> dict:
    lh = state.get("last_hour")
    return {
        "time": {"day_of_july": state["day"], "hour": state["hour_of_day"]},
        "outdoor_c": state["outdoor_c"],
        "wet_bulb_c": state["wet_bulb_c"],
        "outdoor_forecast_c": state["outdoor_forecast_c"],
        "it_utilization": state["it_utilization"],
        "setpoint_c": state["setpoint_c"],
        "supply_air_c": state["supply_air_c"],
        "rack_inlet_c_by_row": state["row_inlet_c"],
        "max_rack_inlet_c": state["max_inlet_c"],
        "inlet_limit_c": cfg.inlet_limit_c,
        "plant": {"chillers": state["chillers"], "running_capacity_kw": state["capacity_kw"],
                  "rated_capacity_kw": state["rated_kw"]},
        "last_hour": None if not lh else {
            "it_kwh": round(lh["it_kwh"], 1), "cooling_kwh": round(lh["cooling_kwh"], 1),
            "chiller_kwh": round(lh["chiller_kwh"], 1), "tower_kwh": round(lh["tower_kwh"], 1),
            "pue": None if lh["pue"] is None else round(lh["pue"], 4),
            "max_rack_inlet_c": lh["max_inlet_c"], "cooling_shortfall_kwh": round(lh["shortfall_kwh"], 1),
            "minutes_over_limit": lh["minutes_over_limit"], "peak_cooling_load_kw": round(lh["need_kw_max"], 1)},
        "last_action": None if last is None else {
            "requested_c": last.requested_c, "applied_c": last.setpoint_c, "status": last.status,
            "clamps": [f"{c.rule}: {c.why}" for c in last.clamps], "fallback": last.fallback},
    }


def user_message(obs: dict) -> str:
    return ("Data hall state this hour. Temperatures in C, power in kW, energy in kWh.\n"
            "OBSERVATION_JSON\n" + json.dumps(obs, separators=(",", ":"), sort_keys=True))


def observation_from_request(request: dict) -> dict:
    text = request["messages"][0]["content"]
    return json.loads(text.split("OBSERVATION_JSON\n", 1)[1])


def build_request(obs: dict, cfg: HallEnvelopeConfig, model_key: str, max_tokens: int = DEFAULT_MAX_TOKENS,
                  effort: str = DEFAULT_EFFORT, prompt_cache: bool = True) -> dict:
    """The system prompt depends only on the envelope config, so it is the same bytes every hour and is
    the cached prefix; everything hourly is in the user message."""
    system: str | list = system_prompt(cfg)
    if prompt_cache:
        system = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
    return {
        "model": MODELS[model_key]["id"],
        "max_tokens": max_tokens,
        "system": system,
        "messages": [{"role": "user", "content": user_message(obs)}],
        "output_config": {"effort": effort, "format": {"type": "json_schema", "schema": reply_json_schema()}},
    }
