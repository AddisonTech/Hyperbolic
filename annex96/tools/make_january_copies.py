"""Build the January only copies of the Vermont dataset (PREREG.md, Protecting February, and Gate 3).

    python annex96/tools/make_january_copies.py

Reads the sealed source folder and writes the development folder the simulator is started on:

  - the 25 home files, weather.csv and district_target.csv: the header and the first 744 data rows, unchanged
  - weather.epw: the 8 header lines and the first 744 data rows, unchanged. Rows 745 to 8760 are never read.
    Each is generated: its date and time fields from the 2018 calendar, everything else from January row
    ((n - 1) mod 744) + 1
  - schema.json and the 25 .pth files, unchanged

Source files with rows are read one byte at a time with no read buffer, so nothing after the last January row is
taken from the disk. Every copied row is then compared with the same source row, read the same way. The manifest
(SHA-256 of every file in the copy folder) is written next to this package and committed. The data is not.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

SOURCE_COMMIT = "28ab31e88f9f4e1559bca7be3aaae8c918a20f83"
DATASET = Path("data") / "datasets" / "annex96_ce1_vt_neighborhood"
SOURCE = Path.home() / "annex96_source"
TARGET = Path.home() / "annex96_january"
MANIFEST = Path(__file__).resolve().parents[1] / "january_manifest.json"

JANUARY_ROWS = 744
YEAR = 2018
YEAR_ROWS = 8760
HOMES = 25
EPW_HEADER_LINES = 8
EPW_DATE_FIELDS = 5  # year, month, day, hour, minute


def read_lines(path: Path, count: int) -> list[bytes]:
    """The first `count` lines as bytes, line endings kept. No buffering: reading stops at the last one."""
    lines = []
    with open(path, "rb", buffering=0) as f:
        for n in range(count):
            line = f.readline()
            if not line.endswith(b"\n"):
                raise ValueError(f"{path.name}: line {n + 1} of {count} is missing or cut short")
            lines.append(line)
    return lines


def epw_rows(january: list[bytes]) -> list[bytes]:
    """A full year of EPW rows from January's 744: those rows, then January repeated under the right dates."""
    if len(january) != JANUARY_ROWS:
        raise ValueError(f"expected {JANUARY_ROWS} January rows, got {len(january)}")
    rows = []
    for n in range(1, YEAR_ROWS + 1):
        day = date(YEAR, 1, 1) + timedelta(days=(n - 1) // 24)
        fields = january[(n - 1) % JANUARY_ROWS].split(b",")
        minute = fields[EPW_DATE_FIELDS - 1]
        stamp = [b"%d" % v for v in (day.year, day.month, day.day, (n - 1) % 24 + 1)] + [minute]
        if n <= JANUARY_ROWS:
            if fields[:EPW_DATE_FIELDS] != stamp:
                raise ValueError(f"EPW row {n}: date fields {fields[:EPW_DATE_FIELDS]} are not {stamp}")
            rows.append(january[n - 1])
        else:
            rows.append(b",".join(stamp + fields[EPW_DATE_FIELDS:]))
    return rows


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dataset_files(source: Path) -> tuple[list[str], list[str]]:
    """Names of the 25 home files and the 25 model files, by name only."""
    homes = sorted(p.name for p in source.glob("resstock-*.csv"))
    models = sorted(p.name for p in source.glob("resstock-*.pth"))
    if len(homes) != HOMES or [Path(h).stem for h in homes] != [Path(m).stem for m in models]:
        raise ValueError(f"expected {HOMES} homes with one model each, found {len(homes)} and {len(models)}")
    return homes, models


def build(source: Path, target: Path) -> dict:
    """Write the copies into an empty or missing folder, check them and return the manifest."""
    if target.exists() and any(target.iterdir()):
        raise SystemExit(f"{target} is not empty. Move it away first, nothing is overwritten.")
    target.mkdir(parents=True, exist_ok=True)
    homes, models = dataset_files(source)
    cut = homes + ["weather.csv", "district_target.csv"]

    for name in cut:
        (target / name).write_bytes(b"".join(read_lines(source / name, 1 + JANUARY_ROWS)))
    epw = read_lines(source / "weather.epw", EPW_HEADER_LINES + JANUARY_ROWS)
    (target / "weather.epw").write_bytes(b"".join(epw[:EPW_HEADER_LINES] + epw_rows(epw[EPW_HEADER_LINES:])))
    whole = ["schema.json"] + models
    for name in whole:
        shutil.copyfile(source / name, target / name)

    checked = check(source, target, cut, whole)
    return {
        "source_commit": SOURCE_COMMIT,
        "source_dataset": DATASET.as_posix(),
        "january_rows": JANUARY_ROWS,
        "rows_checked_against_source": checked,
        "files": {p.name: {"bytes": p.stat().st_size, "sha256": sha256(p)} for p in sorted(target.iterdir())},
    }


def check(source: Path, target: Path, cut: list[str], whole: list[str]) -> int:
    """Compare every copied row with the source row, streaming again. Returns the number of data rows compared."""
    checked = 0
    for name, header in [(n, 1) for n in cut] + [("weather.epw", EPW_HEADER_LINES)]:
        copied = (target / name).read_bytes().splitlines(keepends=True)
        original = read_lines(source / name, header + JANUARY_ROWS)
        for n, (a, b) in enumerate(zip(copied, original), 1):
            if a != b:
                raise ValueError(f"{name}: line {n} differs from the source")
        expected = header + (YEAR_ROWS if name == "weather.epw" else JANUARY_ROWS)
        if len(copied) != expected:
            raise ValueError(f"{name}: {len(copied)} lines, expected {expected}")
        checked += JANUARY_ROWS
    for name in whole:
        if sha256(source / name) != sha256(target / name):
            raise ValueError(f"{name}: differs from the source")
    return checked


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", type=Path, default=SOURCE, help="clone of the exercise repository")
    parser.add_argument("--target", type=Path, default=TARGET, help="folder to write the copies to")
    parser.add_argument("--manifest", type=Path, default=MANIFEST)
    args = parser.parse_args()
    head = subprocess.run(["git", "-C", str(args.source), "rev-parse", "HEAD"], capture_output=True, text=True,
                          check=True).stdout.strip()
    if head != SOURCE_COMMIT:
        raise SystemExit(f"source is at {head}, expected {SOURCE_COMMIT}")
    manifest = build(args.source / DATASET, args.target)
    args.manifest.write_bytes((json.dumps(manifest, indent=2) + "\n").encode())
    print(f"{len(manifest['files'])} files written, {manifest['rows_checked_against_source']} rows match the source")
    print(f"manifest {args.manifest.name} sha256 {sha256(args.manifest)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
