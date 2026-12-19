import argparse
import re
import tomllib
from pathlib import Path

from pixi_v5 import project


def add_parser(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser("build", help="build a registered robot program")
    parser.add_argument("program")
    add_definitions(parser)
    parser.set_defaults(run=run)


def add_definitions(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("-D", dest="definitions", action="append", default=[],
                        metavar="KEY[:TYPE]=VALUE", help="set a CMake cache entry (repeatable)")


def run(args: argparse.Namespace) -> int:
    root = project.root()
    manifest = tomllib.loads((root / "pixi.toml").read_text())
    programs = manifest.get("tool", {}).get("v5", {}).get("program", {})
    if args.program not in programs:
        available = ", ".join(sorted(programs)) or "(none)"
        raise SystemExit(f"pixi v5 build: unknown program {args.program!r}. Available programs: {available}")
    selected = programs[args.program]
    if not isinstance(selected, dict):
        raise SystemExit(f"pixi v5 build: program {args.program!r} must be a TOML table")
    environment = selected.get("environment")
    if (
        not isinstance(environment, str)
        or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]*", environment)
        or environment not in manifest.get("environments", {})
    ):
        raise SystemExit(f"pixi v5 build: program {args.program!r} must select a defined Pixi environment")
    target = selected.get("target", args.program)
    if not isinstance(target, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.+-]*", target):
        raise SystemExit(f"pixi v5 build: invalid CMake target {target!r}")
    return build_program(root, environment, target, args.definitions)


def build_program(root: Path, environment: str, target: str, definitions: list[str]) -> int:
    result = project.pixi(root, "run", "-e", environment, "v5-build", "--target", f"v5-bin-{target}",
                          *(f"-D{item}" for item in definitions))
    if result.returncode:
        return result.returncode
    artifacts = root / "build" / environment / "programs"
    for suffix in (".elf", ".bin"):
        artifact = artifacts / f"{target}{suffix}"
        if not artifact.is_file() or artifact.stat().st_size == 0:
            raise SystemExit(f"pixi v5 build: expected artifact is missing or empty: {artifact}")
    return 0
