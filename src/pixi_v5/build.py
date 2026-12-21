import argparse

from pixi_v5 import project
from pixi_v5.program import Program


def add_parser(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser("build", help="build a registered robot program")
    parser.add_argument("program")
    add_definitions(parser)
    parser.set_defaults(run=run)


def add_definitions(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("-D", dest="definitions", action="append", default=[],
                        metavar="KEY[:TYPE]=VALUE", help="set a CMake cache entry (repeatable)")


async def run(args: argparse.Namespace) -> int:
    program = Program.load(args.program)
    await build(program, args.definitions)
    return 0


async def build(program: Program, definitions: list[str]) -> None:
    await project.pixi(
        program.root, "run", "-e", program.environment, "v5-cmake", "build", program.target,
        *(f"-D{item}" for item in definitions),
    )
