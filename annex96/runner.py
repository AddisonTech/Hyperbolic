"""Starts the exercise's simulator on the January copies, and nothing else (PREREG.md, Protecting February).

    env = start()            # January, 744 hours, one agent per home

What it refuses:

  - any data path inside the sealed source folder, whatever flag is given. Only code is imported from there
  - any step past 743 unless started with final_scoring=True, both when the simulator is set up and on every step
  - data that is not the January copies listed in january_manifest.json, unless started with final_scoring=True
  - a simulator that is not the source folder's own, at the pinned commit and unmodified
  - any network use. The two sizing catalogs have to be in the simulator's cache already, with the recorded hashes
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import socket
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = Path.home() / "annex96_source"
JANUARY = Path.home() / "annex96_january"
JANUARY_MANIFEST = HERE / "january_manifest.json"
CATALOG_MANIFEST = HERE / "catalog_manifest.json"
SOURCE_COMMIT = "28ab31e88f9f4e1559bca7be3aaae8c918a20f83"
LAST_JANUARY_STEP = 743


class Refused(RuntimeError):
    """The run would break a rule in PREREG.md."""


def check_data_path(path: Path, source: Path = SOURCE) -> Path:
    """The resolved path, or Refused if it is the source folder or anything in it (links are followed)."""
    resolved, sealed = Path(path).resolve(), Path(source).resolve()
    if resolved == sealed or sealed in resolved.parents:
        raise Refused(f"{path} is inside the sealed source folder")
    return resolved


def check_step(step: int, final_scoring: bool = False) -> None:
    if step > LAST_JANUARY_STEP and final_scoring is not True:
        raise Refused(f"step {step} is past {LAST_JANUARY_STEP}, the last hour of January")


def check_files(folder: Path, files: dict, exact: bool) -> None:
    """Every listed file is there with its recorded size and hash. With `exact`, nothing else is there either.

    Names, links and sizes are checked for every file before any file is read, so a link out of the folder or a file
    holding more than it should is refused with its contents unread.
    """
    found = {p.name for p in folder.iterdir()} if folder.is_dir() else set()
    wrong = set(files) - found | (found - set(files) if exact else set())
    for name in sorted(set(files) & found):
        path = folder / name
        if path.is_symlink() or path.resolve() != folder.resolve() / name:
            raise Refused(f"{folder.name}: {name} is a link, not a file in the folder")
        if path.stat().st_size != files[name]["bytes"]:
            wrong.add(name)
    if not wrong:
        wrong = {n for n in files if hashlib.sha256((folder / n).read_bytes()).hexdigest() != files[n]["sha256"]}
    if wrong:
        raise Refused(f"{folder.name}: does not match the manifest: {', '.join(sorted(wrong))}")


def check_schema_paths(schema: dict, folder: Path) -> None:
    """Every data file the schema names is a file directly in the data folder."""
    for home in schema["buildings"].values():
        names = [home.get(k) for k in ("energy_simulation", "weather", "carbon_intensity", "pricing",
                                       "district_load_target")]
        names += [home["dynamics"]["attributes"]["filename"], home["pv"]["autosize_attributes"]["epw_filepath"]]
        for name in filter(None, names):
            if (folder / name).resolve().parent != folder:
                raise Refused(f"the schema names a file outside the data folder: {name}")


def refuse_network(*args, **kwargs):
    raise Refused("the simulator tried to use the network")


def import_simulator(source: Path = SOURCE):
    """The source folder's own citylearn, checked, with every way out to the network closed."""
    def git(*args):
        return subprocess.run(["git", "-C", str(source), *args], capture_output=True, text=True,
                              check=True).stdout.strip()

    if git("rev-parse", "HEAD") != SOURCE_COMMIT:
        raise Refused(f"the source folder is not at {SOURCE_COMMIT}")
    if git("status", "--porcelain", "--", "citylearn"):
        raise Refused("the simulator code in the source folder has been modified")
    try:
        importlib.metadata.version("citylearn")
    except importlib.metadata.PackageNotFoundError:
        pass
    else:
        raise Refused("a citylearn package is installed in this environment")
    sys.dont_write_bytecode = True  # leave no files in the source folder
    if str(source) not in sys.path:
        sys.path.insert(0, str(source))
    import citylearn
    from citylearn.data import DataSet

    if Path(citylearn.__file__).resolve().parent != (source / "citylearn").resolve():
        raise Refused(f"citylearn was imported from {citylearn.__file__}")
    DataSet.get_github_contents = refuse_network
    DataSet.get_requests_session = staticmethod(refuse_network)
    socket.socket.connect = refuse_network
    socket.socket.connect_ex = refuse_network
    return citylearn


def start(data: Path = JANUARY, last_step: int = LAST_JANUARY_STEP, final_scoring: bool = False):
    """A simulator environment for steps 0 to `last_step`, one agent per home."""
    folder = check_data_path(data)
    check_step(last_step, final_scoring)
    if final_scoring is not True:
        check_files(folder, json.loads(JANUARY_MANIFEST.read_text())["files"], exact=True)
    schema = json.loads((folder / "schema.json").read_text())
    check_schema_paths(schema, folder)

    import_simulator()
    from citylearn.citylearn import CityLearnEnv
    from citylearn.data import DataSet

    check_files(Path(DataSet().cache_directory) / "misc", json.loads(CATALOG_MANIFEST.read_text())["files"],
                exact=False)

    class GuardedEnv(CityLearnEnv):
        """The simulator, with the step limit checked before the clock moves."""

        def next_time_step(self):
            check_step(self.episode_tracker.episode_start_time_step + self.time_step + 1, final_scoring)
            super().next_time_step()

    return GuardedEnv(schema, root_directory=str(folder), central_agent=False, simulation_start_time_step=0,
                      simulation_end_time_step=last_step, episode_time_steps=last_step + 1)
