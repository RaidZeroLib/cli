import json
import os
import subprocess
import tomllib
from pathlib import Path

# The preset every project builds for V5 with, in the folder pixi v5 upload looks in
PRESET = "v5"


def root() -> Path:
    """The project folder the current folder is in, as find gives it: stops if there's none."""
    folder = find()
    if folder is None:
        raise SystemExit("pixi v5: not inside a project (no folder with pixi.toml and CMakeLists.txt)")
    return folder


def find() -> Path | None:
    """The project folder the current folder is in, if any: the nearest folder up from it with pixi.toml and
    CMakeLists.txt."""
    start = Path.cwd()
    for folder in [start, *start.parents]:
        if (folder / "pixi.toml").exists() and (folder / "CMakeLists.txt").exists():
            return folder
    return None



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


def pixi(root: Path, command: str, *arguments: str, capture_output: bool = False) -> subprocess.CompletedProcess:
    """Runs a pixi command on the project, such as run with the arguments build."""
    manifest = str((root / "pixi.toml").resolve())
    return subprocess.run(["pixi", command, "--manifest-path", manifest, *arguments], cwd=root, env=outside_pixi(),
                          capture_output=capture_output)


def pixi_exec(arguments: list[str]) -> subprocess.CompletedProcess:
    """Runs pixi exec: a command in a temporary environment."""
    return subprocess.run(["pixi", "exec", *arguments], env=outside_pixi(), stdout=subprocess.PIPE)


def outside_pixi() -> dict[str, str]:
    """The environment without pixi's variables, so pixi works on the project, not on the one pixi v5 may run in."""
    return {name: value for name, value in os.environ.items() if not name.startswith("PIXI_")}
