"""Copy the Data Hall page's three.js and font files into docs/hall/vendor from the official npm packages.

The page loads nothing from outside the site. Each package below is fetched from the npm registry
at a pinned version, its tarball is checked against the sha512 integrity the registry publishes,
and only the files listed are copied out, byte for byte, with the package's license file.
docs/hall/vendor/README.md is written with every file's sha256.

    .venv\\Scripts\\python scripts\\vendor_hall.py           # fetch, verify and write
    .venv\\Scripts\\python scripts\\vendor_hall.py --check   # fetch, verify and compare with the files on disk

Needs the network (registry.npmjs.org) and nothing else. tests/test_hall.py checks the files on
disk against the hashes in the README with no network.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import sys
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "docs" / "hall" / "vendor"
REGISTRY = "https://registry.npmjs.org"

THREE_EXAMPLES = ["controls/OrbitControls.js", "objects/Reflector.js", "shaders/CopyShader.js",
                  "shaders/LuminosityHighPassShader.js", "postprocessing/EffectComposer.js",
                  "postprocessing/RenderPass.js", "postprocessing/ShaderPass.js",
                  "postprocessing/UnrealBloomPass.js"]

# (npm package, version, what it is, license, {path in the package: path under docs/hall/vendor})
PACKAGES = [
    ("three", "0.128.0", "three.js r128", "MIT",
     {"package/LICENSE": "three/LICENSE", "package/build/three.min.js": "three/build/three.min.js",
      **{f"package/examples/js/{p}": f"three/examples/js/{p}" for p in THREE_EXAMPLES}}),
    ("@fontsource/barlow-condensed", "5.3.0", "Barlow Condensed 500 and 600, latin, woff2", "OFL-1.1",
     {"package/LICENSE": "fonts/barlow-condensed/LICENSE",
      **{f"package/files/barlow-condensed-latin-{w}-normal.woff2": f"fonts/barlow-condensed/barlow-condensed-latin-{w}-normal.woff2"
         for w in (500, 600)}}),
    ("@fontsource/ibm-plex-sans", "5.3.0", "IBM Plex Sans 400, 500 and 600, latin, woff2", "OFL-1.1",
     {"package/LICENSE": "fonts/ibm-plex-sans/LICENSE",
      **{f"package/files/ibm-plex-sans-latin-{w}-normal.woff2": f"fonts/ibm-plex-sans/ibm-plex-sans-latin-{w}-normal.woff2"
         for w in (400, 500, 600)}}),
]


def get(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as r:
        return r.read()


def fetch(name: str, version: str) -> tuple[dict, dict[str, bytes]]:
    """The registry's record for name@version and the files of its tarball, after the integrity check."""
    meta = json.loads(get(f"{REGISTRY}/{name}/{version}"))
    if meta.get("version") != version:
        raise SystemExit(f"{name}: registry gave version {meta.get('version')}, not {version}")
    tgz = get(meta["dist"]["tarball"])
    algo, want = meta["dist"]["integrity"].split("-", 1)
    if base64.b64encode(hashlib.new(algo, tgz).digest()).decode() != want:
        raise SystemExit(f"{name}@{version}: tarball does not match the registry's {algo} integrity")
    files = {}
    with tarfile.open(fileobj=io.BytesIO(tgz), mode="r:gz") as tar:
        for m in tar.getmembers():
            if m.isfile():
                files[m.name] = tar.extractfile(m).read()
    return meta, files


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def readme(rows: list[tuple[str, str, str, str, str, str, list[tuple[str, str, str]]]]) -> str:
    out = ["# Data Hall vendor files", "",
           "Third-party files the Data Hall page (`docs/hall/index.html`) loads from the site itself, so the page "
           "makes no outside requests. Each is copied byte for byte from the official npm package named below, "
           "fetched from registry.npmjs.org at the pinned version and checked against the sha512 integrity the "
           "registry publishes. `scripts/vendor_hall.py` writes them and this file; `--check` fetches the packages "
           "again and compares. Nothing here is changed from the package.", ""]
    for name, version, what, lic, tarball, integrity, files in rows:
        out += [f"## {name} {version}", "", f"{what}. License: {lic}, in the `LICENSE` file beside the files.", "",
                f"- Tarball: {tarball}", f"- Integrity: `{integrity}`", "",
                "| File | From the package | sha256 |", "|---|---|---|"]
        out += [f"| `{dest}` | `{src}` | `{digest}` |" for dest, src, digest in files]
        out.append("")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="compare with the files on disk instead of writing")
    a = ap.parse_args(argv)
    rows, wanted, problems = [], {}, []
    for name, version, what, lic, picks in PACKAGES:
        meta, files = fetch(name, version)
        listed = []
        for src, dest in picks.items():
            if src not in files:
                raise SystemExit(f"{name}@{version}: no {src} in the package")
            wanted[dest] = files[src]
            listed.append((dest, src.removeprefix("package/"), sha256(files[src])))
        rows.append((name, version, what, lic, meta["dist"]["tarball"], meta["dist"]["integrity"], listed))
        print(f"{name}@{version}: integrity OK, {len(picks)} files")
    wanted["README.md"] = readme(rows).encode("utf-8")
    for dest, data in wanted.items():
        path = VENDOR / dest
        if a.check:
            if not path.is_file() or path.read_bytes() != data:
                problems.append(dest)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    if a.check:
        print("vendor files: " + ("match the packages" if not problems else "differ: " + ", ".join(problems)))
        return 1 if problems else 0
    print(f"wrote {len(wanted)} files under {VENDOR.relative_to(ROOT).as_posix()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
