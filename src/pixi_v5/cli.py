import argparse

from pixi_v5 import __version__


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pixi v5", description="Create, build and upload VEX V5 robot programs.")
    parser.add_argument("--version", action="version", version=f"pixi-v5 {__version__}")

    commands = parser.add_subparsers(dest="command", required=True)

    args = parser.parse_args(argv)
    return args.run(args)
