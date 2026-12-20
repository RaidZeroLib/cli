import asyncio
import os
import signal
import subprocess
import sys
from contextlib import suppress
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


async def pixi(root: Path | None, command: str, *args: str, capture: bool = False) -> bytes:
    """Run Pixi in a workspace, or without one for temporary environments."""
    manifest = ["--manifest-path", str((root / "pixi.toml").resolve())] if root is not None else []
    argv = ["pixi", command, *manifest, *args]
    process = await asyncio.create_subprocess_exec(
        *argv, cwd=root, stdout=asyncio.subprocess.PIPE if capture else None,
        start_new_session=os.name == "posix",
    )

    try:
        stdout, _ = await process.communicate()
    except asyncio.CancelledError:
        await _stop_process_tree(process)
        raise

    if process.returncode:
        raise subprocess.CalledProcessError(process.returncode, argv, output=stdout)
    
    return stdout or b""


async def _stop_process_tree(process: asyncio.subprocess.Process) -> None:
    """Stop Pixi and its build tools when the command is cancelled."""
    if process.returncode is not None:
        return
    
    with suppress(ProcessLookupError):
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGTERM)
            try:
                async with asyncio.timeout(2):
                    await process.wait()
            except TimeoutError:
                os.killpg(process.pid, signal.SIGKILL)
        else:
            kill = await asyncio.create_subprocess_exec(
                "taskkill", "/PID", str(process.pid), "/T", "/F",
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            )
            if await kill.wait():
                process.kill()
    
    await process.wait()


def _parse_prefix(output: bytes, label: str) -> Path:
    path = Path(os.fsdecode(output).strip())
    if not path.is_absolute():
        raise ValueError(f"could not locate the Pixi prefix for {label}")
    return path


async def get_environment_prefix(root: Path, environment: str) -> Path:
    """Return the environment prefix. Pixi installs or updates the environment as needed."""
    output = await pixi(root, "run", "-e", environment, *_PRINT_PREFIX, capture=True)
    return _parse_prefix(output, environment)


async def install_temporary_package(package: str, channels: list[str]) -> Path:
    """Install a package in a temporary Pixi environment and return its prefix."""
    flags = [arg for channel in [*channels, *CHANNELS] for arg in ("--channel", channel)]
    output = await pixi(None, "exec", *flags, "--force-reinstall", "--spec", package, "--",
                        *_PRINT_PREFIX, capture=True)
    return _parse_prefix(output, package)
