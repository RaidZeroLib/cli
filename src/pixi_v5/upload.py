"""Build a registered program or upload an existing image directly."""

import argparse
import asyncio
from contextlib import AsyncExitStack
from dataclasses import fields, replace
from pathlib import Path

from pixi_v5 import build, ports, v5
from pixi_v5.icons import ICONS
from pixi_v5.program import Program, UploadSettings


def add_parser(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser("upload", help="upload a program to a V5 brain")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("program", nargs="?", help="registered program to build and upload")
    source.add_argument("--file", type=Path, metavar="PROGRAM.bin", help="upload an existing binary without building")
    build.add_definitions(parser)
    parser.add_argument("--slot", type=int, choices=range(1, 9), metavar="1-8")
    parser.add_argument("--name", help="display name on the brain")
    parser.add_argument("--description", help="description on the brain")
    parser.add_argument("--icon", choices=ICONS)
    parser.add_argument("--after", choices=("screen", "run", "none"), help="action after upload")
    parser.add_argument("--port", help="serial port of the brain or controller")
    parser.set_defaults(run=run)


async def run(args: argparse.Namespace) -> int:
    if args.file is not None and args.definitions:
        raise ValueError("-D requires a program to build")

    program = Program.load(args.program) if args.program is not None else None
    binary = program.binary if program else args.file

    defaults = program.upload if program else UploadSettings(name=binary.stem)
    options = {field.name for field in fields(UploadSettings)}
    overrides = {key: value for key, value in vars(args).items() if key in options and value is not None}
    settings = replace(defaults, **overrides)

    data = None if program else _read_binary(binary)
    device = ports.find_device(args.port)
    async with AsyncExitStack() as resources:
        async with asyncio.TaskGroup() as tasks:
            if program:
                tasks.create_task(build.build(program, args.definitions))
            connection = await resources.enter_async_context(device.connect())
            await resources.enter_async_context(connection.download_channel())

        if data is None:
            data = _read_binary(binary)
        print(f"Uploading {binary.name} to slot {settings.slot} via {device.system}")
        display_name = await v5.upload_program(
            connection, data, settings.slot, settings.name, description=settings.description,
            icon=ICONS[settings.icon or "robot"], after=v5.AfterUpload[settings.after.upper()], ide="pixi-v5",
        )

    print(f"Uploaded {display_name} to slot {settings.slot}")
    return 0


def _read_binary(binary: Path) -> bytes:
    data = binary.read_bytes()
    if not data:
        raise ValueError(f"empty program binary: {binary}")
    return data
