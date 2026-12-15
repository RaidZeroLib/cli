import argparse
import json
import os
import subprocess
import tomllib
from pathlib import Path


def add_parser(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser("build", help="build the robot program: the project's build task")
    parser.set_defaults(run=run)


# The preset every project builds for V5 with, in the folder pixi v5 upload looks in
PRESET = "v5"


def run(args: argparse.Namespace) -> int:
    root = project_root(Path.cwd())
    if not has_task(root, "build"):
        raise SystemExit("pixi v5 build: this project has no build task. A library that uses no platform builds and runs "
                         "its tests with pixi run test.")
    return pixi(root, "run", "build").returncode


def has_task(root: Path, task: str) -> bool:
    """Whether pixi.toml has the task, for the whole project or in a feature."""
    manifest = tomllib.loads((root / "pixi.toml").read_text())
    features = [manifest, *manifest.get("feature", {}).values()]
    return any(task in feature.get("tasks", {}) for feature in features)


def build_folder(root: Path) -> Path:
    """The folder the v5 preset builds in: its binaryDir in CMakePresets.json, or build/ without one."""
    path = root / "CMakePresets.json"
    presets = json.loads(path.read_text()).get("configurePresets", []) if path.exists() else []
    by_name = {preset.get("name"): preset for preset in presets}
    pending = [PRESET]
    while pending:
        preset = by_name.get(pending.pop(0), {})
        if "binaryDir" in preset:
            folder = preset["binaryDir"].replace("${sourceDir}", str(root)).replace("${presetName}", PRESET)
            # A relative binaryDir is relative to the project
            return root / folder
        inherits = preset.get("inherits", [])
        pending += [inherits] if isinstance(inherits, str) else inherits
    return root / "build"


def pixi(root: Path, command: str, *arguments: str) -> subprocess.CompletedProcess:
    """Runs a pixi command on the project, such as run with the arguments build."""
    manifest = str((root / "pixi.toml").resolve())
    return subprocess.run(["pixi", command, "--manifest-path", manifest, *arguments], cwd=root, env=outside_pixi())


def pixi_exec(arguments: list[str]) -> subprocess.CompletedProcess:
    """Runs pixi exec: a command in a temporary environment."""
    return subprocess.run(["pixi", "exec", *arguments], env=outside_pixi())


def outside_pixi() -> dict[str, str]:
    """The environment without pixi's variables, so pixi works on the project, not on the one pixi v5 may run in."""
    return {name: value for name, value in os.environ.items() if not name.startswith("PIXI_")}


def project_root(start: Path) -> Path:
    root = find_project(start)
    if root is None:
        raise SystemExit("pixi v5: not inside a project (no folder with pixi.toml and CMakeLists.txt)")
    return root


def find_project(start: Path) -> Path | None:
    """The project folder start is in, if any: the nearest folder with pixi.toml and CMakeLists.txt."""
    for folder in [start, *start.parents]:
        if (folder / "pixi.toml").exists() and (folder / "CMakeLists.txt").exists():
            return folder
    return None
