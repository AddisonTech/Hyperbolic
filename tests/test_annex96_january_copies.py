"""The January copier, on a small made up dataset. No exercise data is needed."""

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load():
    path = ROOT / "annex96" / "tools" / "make_january_copies.py"
    spec = importlib.util.spec_from_file_location("annex96_make_january_copies", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


mj = load()


def epw_line(n, weather):
    day, hour = divmod(n - 1, 24)
    return b"2018,1,%d,%d,1,?9,%s\n" % (day + 1, hour + 1, weather)


@pytest.fixture
def source(tmp_path):
    """25 homes whose rows after January are marked FEBRUARY, so any leak shows."""
    folder = tmp_path / "source"
    folder.mkdir()
    january = b"".join(b"%d,1.50\r\n" % n for n in range(1, 745))
    for name in [f"resstock-{i}" for i in range(25)] + ["weather", "district_target"]:
        (folder / f"{name}.csv").write_bytes(b"a,b\r\n" + january + b"FEBRUARY,9\r\n" * 5)
    for i in range(25):
        (folder / f"resstock-{i}.pth").write_bytes(b"\x00\r\n\xff" + bytes([i]))
    (folder / "schema.json").write_text(json.dumps({"x": 1}))
    epw = b"".join(b"HEADER %d\n" % n for n in range(8))
    epw += b"".join(epw_line(n, b"%d.25" % n) for n in range(1, 745)) + b"2018,2,1,1,1,?9,FEBRUARY\n" * 5
    (folder / "weather.epw").write_bytes(epw)
    return folder


def test_copies_hold_january_and_nothing_later(source, tmp_path):
    target = tmp_path / "january"
    manifest = mj.build(source, target)
    assert len(manifest["files"]) == 25 + 25 + 4
    assert manifest["rows_checked_against_source"] == 28 * 744
    for path in target.iterdir():
        assert b"FEBRUARY" not in path.read_bytes()
        assert manifest["files"][path.name]["sha256"] == mj.sha256(path)
    lines = (target / "resstock-0.csv").read_bytes().splitlines(keepends=True)
    assert len(lines) == 745 and lines[0] == b"a,b\r\n" and lines[-1] == b"744,1.50\r\n"
    assert (target / "resstock-3.pth").read_bytes() == b"\x00\r\n\xff\x03"


def test_epw_repeats_january_weather_under_the_2018_calendar(source, tmp_path):
    mj.build(source, tmp_path / "january")
    lines = (tmp_path / "january" / "weather.epw").read_bytes().splitlines()
    assert len(lines) == 8 + 8760
    row = lambda n: lines[7 + n]  # noqa: E731
    assert row(744) == b"2018,1,31,24,1,?9,744.25"
    assert row(745) == b"2018,2,1,1,1,?9,1.25"  # 745 is 1 February hour 1 and takes January row 1
    assert row(1416) == b"2018,2,28,24,1,?9,672.25"  # 744 + 28 x 24, no leap day in 2018
    assert row(1417) == b"2018,3,1,1,1,?9,673.25"
    assert row(8760) == b"2018,12,31,24,1,?9,576.25"  # 8760 - 11 x 744


def test_reading_stops_at_the_last_requested_line(tmp_path):
    path = tmp_path / "x.csv"
    path.write_bytes(b"h\n1\n2\n3\n")
    assert mj.read_lines(path, 3) == [b"h\n", b"1\n", b"2\n"]
    with pytest.raises(ValueError, match="missing"):
        mj.read_lines(path, 5)


def test_a_changed_row_is_caught(source, tmp_path):
    target = tmp_path / "january"
    mj.build(source, target)
    data = (target / "weather.csv").read_bytes()
    (target / "weather.csv").write_bytes(data.replace(b"\n9,1.50", b"\n9,1.51"))
    with pytest.raises(ValueError, match="weather.csv: line 10"):
        mj.check(source, target, ["weather.csv"], [])


def test_an_existing_folder_is_not_overwritten(source, tmp_path):
    target = tmp_path / "january"
    target.mkdir()
    (target / "keep.txt").write_text("x")
    with pytest.raises(SystemExit, match="not empty"):
        mj.build(source, target)
