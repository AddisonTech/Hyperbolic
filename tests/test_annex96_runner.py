"""The Annex 96 runner's refusals. None of these need the simulator or the exercise's data."""

import hashlib
import importlib.util
import json
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load():
    spec = importlib.util.spec_from_file_location("annex96_runner", ROOT / "annex96" / "runner.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


rn = load()


@pytest.fixture
def no_simulator(monkeypatch):
    """Fails the test if a refusal comes too late, after the simulator is imported."""
    monkeypatch.setattr(rn, "import_simulator", lambda *a: pytest.fail("the simulator was imported"))


def listing(files):
    """Manifest entries for made up file contents."""
    return {n: {"bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()} for n, b in files.items()}


@pytest.fixture
def no_reading(monkeypatch):
    """Fails the test if any file is opened."""
    for name in ("read_bytes", "read_text", "open"):
        monkeypatch.setattr(Path, name, lambda self, *a, **k: pytest.fail(f"{self.name} was read"))
    monkeypatch.setattr("builtins.open", lambda file, *a, **k: pytest.fail(f"{file} was read"))


@pytest.mark.parametrize("inside", ["", "data", "data/datasets/annex96_ce1_vt_neighborhood", "data/../citylearn"])
@pytest.mark.parametrize("final_scoring", [False, True])
def test_the_source_folder_is_refused_with_or_without_the_flag(no_simulator, inside, final_scoring):
    with pytest.raises(rn.Refused, match="sealed source folder"):
        rn.start(rn.SOURCE / inside, final_scoring=final_scoring)


def test_a_way_around_into_the_source_folder_is_refused(tmp_path):
    source = tmp_path / "sealed"
    (source / "data").mkdir(parents=True)
    with pytest.raises(rn.Refused):
        rn.check_data_path(tmp_path / "elsewhere" / ".." / "sealed" / "data", source)
    assert rn.check_data_path(tmp_path / "sealed_not", source) == (tmp_path / "sealed_not").resolve()


def test_steps_past_january_are_refused_without_the_flag(no_simulator, tmp_path):
    rn.check_step(743)
    rn.check_step(744, final_scoring=True)
    for flag in (False, None, 1, "yes"):
        with pytest.raises(rn.Refused, match="step 744 is past 743"):
            rn.check_step(744, final_scoring=flag)
    with pytest.raises(rn.Refused, match="step 1415"):
        rn.start(tmp_path, last_step=1415)


def test_data_that_is_not_in_the_manifest_is_refused(no_simulator, tmp_path):
    (tmp_path / "a.csv").write_bytes(b"january")
    files = listing({"a.csv": b"january"})
    rn.check_files(tmp_path, files, exact=True)
    (tmp_path / "b.csv").write_bytes(b"more")
    rn.check_files(tmp_path, files, exact=False)
    with pytest.raises(rn.Refused, match="b.csv"):
        rn.check_files(tmp_path, files, exact=True)
    (tmp_path / "a.csv").write_bytes(b"changed")  # the same size, so only the hash can tell
    with pytest.raises(rn.Refused, match="a.csv"):
        rn.check_files(tmp_path, files, exact=False)
    with pytest.raises(rn.Refused, match="does not match the manifest"):
        rn.start(tmp_path)


def test_an_oversized_file_is_refused_unread(tmp_path, request):
    # b.csv has an extra row. a.csv is fine and comes first, and is not read either.
    (tmp_path / "a.csv").write_bytes(b"1\n")
    (tmp_path / "b.csv").write_bytes(b"1\n2\n")
    request.getfixturevalue("no_reading")
    with pytest.raises(rn.Refused, match="does not match the manifest: b.csv"):
        rn.check_files(tmp_path, listing({"a.csv": b"1\n", "b.csv": b"1\n"}), exact=True)


def test_a_link_out_of_the_folder_is_refused_unread(tmp_path, request):
    folder, outside = tmp_path / "approved", tmp_path / "outside"
    folder.mkdir()
    outside.mkdir()
    (outside / "a.csv").write_bytes(b"1\n")
    try:
        os.symlink(outside / "a.csv", folder / "a.csv")
    except OSError:  # Windows without the right to make symbolic links: a junction leads outside just the same
        import _winapi
        _winapi.CreateJunction(str(outside), str(folder / "a.csv"))
    request.getfixturevalue("no_reading")
    with pytest.raises(rn.Refused, match="a.csv is a link"):
        rn.check_files(folder, listing({"a.csv": b"1\n"}), exact=True)


def test_a_symbolic_link_is_refused_unread_wherever_it_points(tmp_path, monkeypatch, request):
    # The link flag alone is enough. It is set by hand here so that this runs on every system.
    (tmp_path / "a.csv").write_bytes(b"1\n")
    monkeypatch.setattr(Path, "is_symlink", lambda self: self.name == "a.csv")
    request.getfixturevalue("no_reading")
    with pytest.raises(rn.Refused, match="a.csv is a link"):
        rn.check_files(tmp_path, listing({"a.csv": b"1\n"}), exact=True)


def test_a_schema_that_points_outside_the_data_folder_is_refused(tmp_path):
    folder = tmp_path.resolve()

    def schema(weather):
        return {"buildings": {"a": {"energy_simulation": "a.csv", "weather": weather, "pricing": None,
                                    "dynamics": {"attributes": {"filename": "a.pth"}},
                                    "pv": {"autosize_attributes": {"epw_filepath": "weather.epw"}}}}}

    rn.check_schema_paths(schema("weather.csv"), folder)
    for weather in ("../weather.csv", str(tmp_path.parent / "weather.csv")):
        with pytest.raises(rn.Refused, match="outside the data folder"):
            rn.check_schema_paths(schema(weather), folder)


def test_network_use_is_refused():
    with pytest.raises(rn.Refused, match="network"):
        rn.refuse_network("data/misc")


def test_manifests_are_complete():
    january = json.loads(rn.JANUARY_MANIFEST.read_text())
    assert january["source_commit"] == rn.SOURCE_COMMIT and january["january_rows"] == 744
    assert len(january["files"]) == 25 + 25 + 4
    catalogs = json.loads(rn.CATALOG_MANIFEST.read_text())
    assert catalogs["tag"] == "v2.3.1" and len(catalogs["files"]) == 2
