// Constants of the JS hall model. Every figure is either calibrated against the recorded SustainDC month
// (docs/hall/datahall.json, through docs/hall/tools/calibrate.mjs) or an assumption, marked as such.
//
// Determinism: the simulator, the envelope, the monitor and the controllers use only + - * /, Math.sqrt,
// Math.min, Math.max, Math.floor, Math.abs, Math.round and Math.imul, which IEEE 754 and ECMAScript define
// exactly, so the same scenario and seed give bit-identical results in Node and in any browser.

export const DT_S = 5; // physics step, seconds
export const CP_AIR = 1006; // J/(kg K)

// Hall layout, the page's scene: 4 rows of 12 racks, two hot aisle pods (rows 0 and 1, rows 2 and 3).
export const ROWS = 4;
export const RACKS_PER_ROW = 12;
export const RACKS = ROWS * RACKS_PER_ROW;
export const SEGS = 6; // zones along each aisle, 2 racks each
export const ROW_Z = [-3.3, -1.1, 1.1, 3.3];
export const rackX = j => -3.3 + 0.6 * j;
export const segX = s => -3.0 + 1.2 * s;
export const POD_Z = [-2.2, 2.2];
export const podOfRow = r => (r < 2 ? 0 : 1);
// SustainDC's supply approach per row (utils/dc_config.json): rack inlet = supply air + approach.
export const ROW_APPROACH_C = [5.3, 5.0, 5.0, 5.3];

// SustainDC's 20 racks' shares of IT power at the baseline (calibrate.mjs, rack_share). Scene rack j of row r
// shows SustainDC rack r*5+floor(j*5/12), as the page's Data hall run mode does, and carries its share of it.
const SDC_SHARE = [0.06024, 0.04439, 0.04756, 0.04756, 0.04756, 0.04706, 0.04706, 0.04706, 0.04706, 0.04706,
  0.04706, 0.04706, 0.04706, 0.05962, 0.04706, 0.04756, 0.04122, 0.06024, 0.06024, 0.06024];
export const RACK_SHARE = (() => {
  const count = new Array(20).fill(0), map = [];
  for (let r = 0; r < ROWS; r++) for (let j = 0; j < RACKS_PER_ROW; j++) { const k = r * 5 + Math.floor(j * 5 / 12); map.push(k); count[k]++; }
  let tot = 0;
  const raw = map.map(k => SDC_SHARE[k] / count[k]);
  raw.forEach(v => { tot += v; });
  return raw.map(v => v / tot);
})();

// IT power for the whole hall, kW: polynomial in utilization u and t = inlet - approach - 18 C, fitted on 1,324
// clean hours of the recorded month (RMSE 0.17 kW). Outside the calibrated range t is held at its edge.
export const IT_COEF = [764.04073, 591.606878, 36.295498, -0.884483, -0.141284, 0.247362];
export const IT_T_RANGE = [-3.2, 6.0];
export const SERVER_DT_C = 12; // assumption: server air temperature rise, sets each rack's airflow

// Plant power (chiller compressors and tower fans, SustainDC's HVAC power), kW, for heat q (MW) removed by the
// chillers: q * (c0 + c1 o + c2 o^2 + c3 q' + c4 t), o outdoor C, q' = q scaled to the full plant's part load,
// t = supply air setpoint - 18 C. Fitted on the same hours (RMSE 11 kW on about 433 kW).
export const PLANT_COEF = [-439.282333, -4.222369, 0.097262, 860.839593, -36.910499];
export const PLANT_Q_RANGE = [0.9, 1.6];
export const PLANT_O_RANGE = [18, 40];
export const PLANT_MIN_KW_PER_MW = 150; // floor, a COP of 6.7

// Chiller plant (as the Python testbed): SustainDC's rated capacity carried by two duty chillers, a standby of
// the same size that starts by itself after a trip.
export const RATED_W = 2307120;
export const UNIT_W = RATED_W / 2;
export const CHILLERS = ['CH-1', 'CH-2', 'CH-3'];
export const STANDBY_START_S = 1800; // the Python testbed's assumption
export const CHILLER_RAMP_S = 120; // assumption: a restarted chiller reaches full capacity in 2 minutes
export const CHW_SETPOINT_C = 7.0; // assumption
export const CHW_CAPACITANCE_J_PER_K = 104e6; // chilled water inventory, about 25 m3 (docs/DATAHALL.md)
export const CHW_PULL_S = 300; // assumption: chillers pull the loop back to its setpoint over about 5 minutes

// CRAHs, the page's four units. Assumptions: airflow, coil effectiveness, fan power (SustainDC does not count
// CRAH fans; they are added here because fan speed is a control lever).
export const CRAHS = ['CRAH-1', 'CRAH-2', 'CRAH-3', 'CRAH-4'];
export const CRAH_POS = [[-6.2, -2.2], [-6.2, 2.2], [6.2, -2.2], [6.2, 2.2]];
export const CRAH_MAX_KG_S = 38;
export const CRAH_FAN_KW = 11; // each, at full speed, cube law
export const CRAH_FAN_RAMP_PER_S = 0.02;
export const COIL_EFFECTIVENESS = 0.6; // sized so 15.0 C supply air is just reachable with 7 C water at full load
export const COIL_TAU_S = 20;

// Airflow zone grid (assumptions): a cold zone in front of each row segment, a hot zone per pod segment.
export const TAU_COLD_S = 40;
export const TAU_HOT_S = 50;
export const MIX_COLD_PER_S = 0.01; // neighbor mixing along an aisle
export const MIX_HOT_PER_S = 0.015;
export const MIX_CENTER_PER_S = 0.05; // rows 1 and 2 share the center cold aisle
export const LEAK = 0.005; // recirculation through a sealed containment
export const LEAK_END = 0.02; // extra at the row ends
export const HOTSPOT_C = 1.0; // a rack's inlet rises with its own and its neighbors' power density

// Envelope and limits, as hyperbolic/hall_envelope.py.
export const SETPOINT_MIN_C = 15.0;
export const SETPOINT_MAX_C = 21.6;
export const MAX_CHANGE_C_PER_HOUR = 4.0;
export const INLET_LIMIT_C = 27.0;
export const MAX_APPROACH_C = 5.3;
export const BASELINE_SETPOINT_C = 18.0;
// Added for the CRAH fan speed, the second lever (not in the Python envelope).
export const FAN_MIN_PCT = 40;
export const FAN_MAX_PCT = 100;
export const FAN_MAX_CHANGE_PCT_PER_MIN = 20;
export const BASELINE_FAN_PCT = 100;

// Load noise per seed (seed 0 has none): AR(1) on the hall and on each rack.
export const NOISE_HALL = 0.02;
export const NOISE_RACK = 0.04;
export const NOISE_PHI = 0.996; // per 5 s step, about 20 minutes

export const WARMUP_S = 1800;
