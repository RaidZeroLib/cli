import os
import subprocess
import sys
from pathlib import Path

CHANNELS = ["https://prefix.dev/ryan4253/raidzerolib", "https://prefix.dev/conda-forge"]
# Use the CLI interpreter even when the selected environment contains only data.
_PRINT_PREFIX = (sys.executable, "-I", "-S", "-c", "import os; print(os.environ['CONDA_PREFIX'])")


def root() -> Path:
    """Find the nearest V5 project containing the current directory."""
    start = Path.cwd()
    for folder in (start, *start.parents):
        if (folder / "pixi.toml").is_file() and (folder / "CMakeLists.txt").is_file():
            return folder
    raise ValueError("not inside a V5 project")


def pixi(root: Path | None, command: str, *args: str, capture: bool = False) -> subprocess.CompletedProcess:
    """Run Pixi in a workspace, or without one for temporary environments."""
    manifest = ["--manifest-path", str((root / "pixi.toml").resolve())] if root is not None else []
    return subprocess.run(
        ["pixi", command, *manifest, *args], cwd=root, check=True,
        stdout=subprocess.PIPE if capture else None,
    )


def _parse_prefix(result: subprocess.CompletedProcess, label: str) -> Path:
    path = Path(os.fsdecode(result.stdout).strip())
    if not path.is_absolute():
        raise ValueError(f"could not locate the Pixi prefix for {label}")
    return path


def get_environment_prefix(root: Path, environment: str) -> Path:
    """Return the environment prefix. Pixi installs or updates the environment as needed."""
    result = pixi(root, "run", "-e", environment, *_PRINT_PREFIX, capture=True)
    return _parse_prefix(result, environment)


def install_temporary_package(package: str, channels: list[str]) -> Path:
    """Install a package in a temporary Pixi environment and return its prefix."""
    flags = [arg for channel in [*channels, *CHANNELS] for arg in ("--channel", channel)]
    result = pixi(None, "exec", *flags, "--force-reinstall", "--spec", package, "--",
                  *_PRINT_PREFIX, capture=True)
    return _parse_prefix(result, package)
