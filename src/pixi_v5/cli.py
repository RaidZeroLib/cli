import argparse
import subprocess
import sys

from pixi_v5 import __version__, build, new, upload, v5


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pixi v5", description="Create, build and upload VEX V5 robot programs.")
    parser.add_argument("--version", action="version", version=f"pixi-v5 {__version__}")

    commands = parser.add_subparsers(dest="command", required=True)
    new.add_parser(commands)
    build.add_parser(commands)
    upload.add_parser(commands)

    args = parser.parse_args(argv)
    try:
        return args.run(args)
    except subprocess.CalledProcessError as error:
        return error.returncode if error.returncode > 0 else 128 - error.returncode
    except (ValueError, OSError, v5.V5Error) as error:
        print(f"pixi v5: {error}", file=sys.stderr)
        return 1
