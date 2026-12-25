import argparse
import shutil

from pixi_v5 import project


def add_parser(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser("clean", help="delete the project's build folder")
    parser.set_defaults(run=run)


async def run(args: argparse.Namespace) -> int:
    build = project.root() / "build"
    if build.exists():
        shutil.rmtree(build)
    return 0
