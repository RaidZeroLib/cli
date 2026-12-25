import argparse
import asyncio
import subprocess

from rich.text import Text

from pixi_v5 import __version__, build, dashboard, debug, devices, new, programs, terminal, upload
from pixi_v5.protocol import V5Error
from pixi_v5.ui import stderr


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pixi v5", description="Create, build and upload VEX V5 robot programs.")
    parser.add_argument("--version", action="version", version=f"pixi-v5 {__version__}")

    commands = parser.add_subparsers(dest="command", required=True)
    new.add_parser(commands)
    programs.add_parser(commands)
    devices.add_parser(commands)
    build.add_parser(commands)
    upload.add_parser(commands)
    debug.add_parser(commands)
    terminal.add_parser(commands)
    dashboard.add_parser(commands)

    args = parser.parse_args(argv)
    try:
        return asyncio.run(args.run(args))
    except* (ValueError, OSError, V5Error) as errors:
        for error in errors.exceptions:
            stderr.print(Text("pixi v5:", "error"), str(error), soft_wrap=True)
        status = 1
    except* subprocess.CalledProcessError as errors:
        code = errors.exceptions[0].returncode
        status = code if code > 0 else 128 - code
    except* KeyboardInterrupt:
        status = 130
    return status


if __name__ == "__main__":
    raise SystemExit(main())
