"""Check a built wheel and sdist before they are published.

    python -m build --wheel --sdist
    python scripts/check_dist.py dist [--tag v1.2.0]

Fails when:
- there is not exactly one wheel and one sdist, or their version differs from the
  package's ``__version__`` (or from ``--tag``);
- the wheel lacks files the server needs at run time (the in-app runtime, the knowledge
  pages, the rig data, the ``poppet_mcp`` shim);
- any file in either archive names somebody's home directory;
- the wheel's description (the PyPI page) lacks the ``mcp-name`` marker for the server
  named in ``server.json``, which the MCP registry needs to verify ownership;
- the sdist carries the repository's proof and research folders, or is over 2 MB.

``twine check`` covers the metadata; this covers the contents.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tarfile
import zipfile
from pathlib import Path

REQUIRED_IN_WHEEL = (
    "marionette_mcp/server.py",
    "marionette_mcp/runtime/inapp.py",
    "marionette_mcp/knowledge/workflow.md",
    "marionette_mcp/data/ue5_quinn_rest.json",
    "marionette_mcp/data/cascadeur_actions.json",
    "marionette_mcp/bench/tasks/walk_cycle.toml",
    "poppet_mcp/__init__.py",
)
# A real account name after Users/ or home/. Placeholders such as <you>, %USERNAME% or
# "yourname" pass, and so does a /home/ or /Users/ inside a URL or a longer path.
HOME_PATH = re.compile(
    rb"(?:[A-Za-z]:[\\/]{1,4}Users|(?<![\w.:/])/(?:home|Users))[\\/]{1,4}([A-Za-z0-9._-]+)",
    re.IGNORECASE,
)
PLACEHOLDERS = {
    b"x",
    b"you",
    b"me",
    b"name",
    b"user",
    b"username",
    b"yourname",
    b"your-name",
    b"runner",
    b"public",
    b"shared",
}
NOT_IN_SDIST = ("/docs/proof/", "/docs/research/", "/docs/verification/", "/dist/", "/.trees/")
MAX_SDIST_BYTES = 2_000_000


def package_version() -> str:
    text = (Path(__file__).resolve().parents[1] / "src/marionette_mcp/__init__.py").read_text(
        encoding="utf-8"
    )
    return re.search(r'^__version__ = "([^"]+)"', text, re.M).group(1)


def home_paths(name: str, data: bytes) -> list[str]:
    return [
        f"{name}: {m.group(0).decode(errors='replace')}"
        for m in HOME_PATH.finditer(data)
        if m.group(1).lower() not in PLACEHOLDERS
    ]


def check(dist: Path, tag: str | None = None) -> list[str]:
    problems: list[str] = []
    wheels, sdists = sorted(dist.glob("*.whl")), sorted(dist.glob("*.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        return [f"expected one wheel and one sdist in {dist}: {len(wheels)} and {len(sdists)}"]
    version = package_version()
    if tag is not None and tag.removeprefix("v") != version:
        problems.append(f"tag {tag} does not match the package version {version}")
    for archive in (wheels[0], sdists[0]):
        if f"-{version}" not in archive.name:
            problems.append(f"{archive.name} is not version {version}")

    with zipfile.ZipFile(wheels[0]) as wheel:
        names = set(wheel.namelist())
        problems += [f"wheel lacks {n}" for n in REQUIRED_IN_WHEEL if n not in names]
        server = json.loads(
            (Path(__file__).resolve().parents[1] / "server.json").read_text("utf-8")
        )
        metadata = next(n for n in names if n.endswith(".dist-info/METADATA"))
        if f"mcp-name: {server['name']}".encode() not in wheel.read(metadata):
            problems.append(f"the wheel's description lacks 'mcp-name: {server['name']}'")
        if server["version"] != version:
            problems.append(f"server.json is version {server['version']}, the package {version}")
        for name in sorted(names):
            problems += home_paths(f"wheel {name}", wheel.read(name))

    if sdists[0].stat().st_size > MAX_SDIST_BYTES:
        problems.append(f"sdist is {sdists[0].stat().st_size} bytes, over {MAX_SDIST_BYTES}")
    with tarfile.open(sdists[0]) as sdist:
        for member in sdist.getmembers():
            if not member.isfile():
                continue
            if any(part in f"/{member.name}" for part in NOT_IN_SDIST):
                problems.append(f"sdist carries {member.name}")
            problems += home_paths(f"sdist {member.name}", sdist.extractfile(member).read())
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("dist", type=Path)
    parser.add_argument("--tag", help="the release tag, e.g. v1.2.0")
    args = parser.parse_args(argv)
    problems = check(args.dist, args.tag)
    for problem in problems:
        print(problem, file=sys.stderr)
    if not problems:
        print(f"{args.dist}: wheel and sdist for {package_version()} are fit to publish")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
