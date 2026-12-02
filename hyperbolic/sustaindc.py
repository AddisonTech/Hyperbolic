"""SustainDC (github.com/HewlettPackard/dc-rl, MIT), pinned to one commit, fetched on demand.

SustainDC is not a Python package (no setup.py or pyproject), so it cannot be a pip dependency.
Instead Hyperbolic pins one commit and the exact files it uses, each with the sha256 of its bytes
at that commit. `fetch()` downloads those files from GitHub into a cache folder outside the
repository and checks every hash; nothing of SustainDC is copied into this repository. After one
fetch everything runs offline.

    python -m hyperbolic hall fetch          # once, needs the network
    python -m hyperbolic hall fetch --check  # verify the cached files against the pins

The modules are loaded by file path under names of their own (sustaindc_datacenter and so on), so
SustainDC's generic package names (envs, utils) never enter sys.path. Its one extra dependency is
PsychroLib 2.5.0 (MIT), which its weather manager imports.

Files used, all unchanged:
  envs/datacenter.py         the rack, server and HVAC model (rack inlet and outlet temperatures,
                             IT power, CRAC cooling load, chiller and cooling tower power, sizing)
  utils/dc_config_reader.py  reads utils/dc_config.json into the configuration the model uses
  utils/dc_config.json       SustainDC's default data hall: 4 rows of 5 racks, HVAC constants
  utils/managers.py          the weather and workload managers (EPW interpolation to 15 minutes,
                             wet bulb by PsychroLib, the workload trace scaled and smoothed)
  data/Weather/USA_NY_New.York-LaGuardia.epw     weather, SustainDC's default New York location
  data/Workload/Alibaba_CPU_Data_Hourly_1.csv    SustainDC's default workload trace
  LICENSE                    MIT, Copyright (c) 2024 Hewlett Packard Enterprise
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
import sys
import urllib.request
from pathlib import Path
from types import ModuleType

REPO = "HewlettPackard/dc-rl"
COMMIT = "a92b4755aca560e34a98d14028dda629eb968482"  # main, 2025-08-25
LICENSE_NOTE = "MIT License, Copyright (c) 2024 Hewlett Packard Enterprise"
PSYCHROLIB = "PsychroLib==2.5.0"

# path at the commit -> (sha256 of the file's bytes at the commit, size in bytes)
FILES = {
    "LICENSE": ("ef0f2b1973f2ea351a8edaca64888b019ae4b08f50d2eaef4fd7643462140da6", 1095),
    "envs/datacenter.py": ("f548ec33a1be55f3b23bde9cda95871bdedb4bc9ae26c948b054e51ce42a9f7a", 27229),
    "utils/dc_config_reader.py": ("2d8c982448fa46e6f57e02570eac41cba998efcef5f8f0c66b92fdf0fe782156", 9752),
    "utils/dc_config.json": ("240c9a8b40e0e570d302e29c8d6b9b75fcf4b6d85f35eabb0cb7f82b4e0bcb0d", 3268),
    "utils/managers.py": ("41856eb279f4c4ab25d5b401b41a13045c820876fed68722674381649a6d6b28", 30932),
    "data/Weather/USA_NY_New.York-LaGuardia.epw": (
        "54b6355a9eb4ce23591bd0e1ccc14fac743dfa11a0f1adf10941c89c13194ac4", 1599461),
    "data/Workload/Alibaba_CPU_Data_Hourly_1.csv": (
        "798882584f4361ae10f06902b940305fa36f2b7893a6b9b30db3e84a4a582de3", 205020),
}
WEATHER_FILE = "USA_NY_New.York-LaGuardia.epw"
WORKLOAD_FILE = "Alibaba_CPU_Data_Hourly_1.csv"


class SustainDCMissing(RuntimeError):
    pass


def cache_dir() -> Path:
    """Where the pinned files live: HYPERBOLIC_SUSTAINDC_DIR, or the user cache folder."""
    override = os.environ.get("HYPERBOLIC_SUSTAINDC_DIR")
    if override:
        return Path(override) / COMMIT
    from platformdirs import user_cache_dir

    return Path(user_cache_dir("hyperbolic", appauthor=False)) / "sustaindc" / COMMIT


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def problems(root: Path | None = None) -> list[str]:
    """Every pinned file that is missing or whose bytes differ from the pin."""
    root = root or cache_dir()
    out = []
    for rel, (digest, size) in FILES.items():
        p = root / rel
        if not p.is_file():
            out.append(f"{rel}: missing")
        elif p.stat().st_size != size or _sha256(p) != digest:
            out.append(f"{rel}: differs from the pinned sha256")
    return out


def available() -> bool:
    return not problems()


def fetch(root: Path | None = None, log=print) -> Path:
    """Download each pinned file at the pinned commit and check its hash. Files already present
    and correct are kept. A file that fails its hash is not kept."""
    root = root or cache_dir()
    for rel, (digest, size) in FILES.items():
        dest = root / rel
        if dest.is_file() and dest.stat().st_size == size and _sha256(dest) == digest:
            continue
        url = f"https://raw.githubusercontent.com/{REPO}/{COMMIT}/{rel}"
        with urllib.request.urlopen(url, timeout=60) as resp:  # noqa: S310 - fixed https URL
            data = resp.read()
        got = hashlib.sha256(data).hexdigest()
        if got != digest or len(data) != size:
            raise SustainDCMissing(f"{rel}: downloaded bytes do not match the pin ({got})")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        log(f"  fetched {rel} ({size} bytes)")
    return root


_MODULES: dict[str, ModuleType] = {}


def _load(name: str, rel: str) -> ModuleType:
    if name in _MODULES:
        return _MODULES[name]
    root = cache_dir()
    bad = problems(root)
    if bad:
        raise SustainDCMissing(f"SustainDC {COMMIT[:7]} is not fetched or does not match its pins "
                               f"({'; '.join(bad[:3])}). Run: python -m hyperbolic hall fetch")
    spec = importlib.util.spec_from_file_location(name, root / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    _MODULES[name] = mod
    return mod


def datacenter() -> ModuleType:
    """envs/datacenter.py: DataCenter_ITModel, calculate_HVAC_power, calculate_chiller_power,
    calculate_avg_CRAC_return_temp, chiller_sizing."""
    return _load("sustaindc_datacenter", "envs/datacenter.py")


def config_reader() -> ModuleType:
    """utils/dc_config_reader.py: DC_Config, which reads utils/dc_config.json beside it."""
    return _load("sustaindc_dc_config_reader", "utils/dc_config_reader.py")


def managers() -> ModuleType:
    """utils/managers.py: Weather_Manager and Workload_Manager (imports psychrolib)."""
    return _load("sustaindc_managers", "utils/managers.py")
