"""Build a registered program or upload an existing image directly."""

import argparse
import asyncio
import gzip
from contextlib import AsyncExitStack
from dataclasses import fields, replace
from datetime import datetime
from pathlib import Path

from pixi_v5 import build, ports, v5
from pixi_v5.program import Program, UploadSettings
from pixi_v5.protocol import FLASH_LIMIT, AfterUpload, Icon
from pixi_v5.transfer import File, Transfer


def add_parser(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser("upload", help="upload a program to a V5 brain")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("program", nargs="?", help="registered program to build and upload")
    source.add_argument("--file", type=Path, metavar="PROGRAM.bin", help="upload an existing binary without building")
    build.add_definitions(parser)
    parser.add_argument("--slot", type=int, choices=range(1, 9), metavar="1-8")
    parser.add_argument("--name", help="display name on the brain")
    parser.add_argument("--description", help="description on the brain")
    icons = ",".join(icon.name.lower() for icon in Icon)
    actions = ",".join(action.name.lower() for action in AfterUpload)
    parser.add_argument("--icon", type=Icon.parse, metavar=f"{{{icons}}}")
    parser.add_argument("--after", type=AfterUpload.parse, metavar=f"{{{actions}}}", help="action after upload")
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
        await _upload(connection, settings, data)

    print(f"Uploaded {settings.name} to slot {settings.slot}")
    return 0


async def _upload(connection: v5.Connection, settings: UploadSettings, data: bytes) -> None:
    slot = settings.slot
    date = datetime.now().isoformat()
    metadata = (
        "[project]\nide=pixi-v5\n"
        f"[program]\nname={settings.name}\nslot={slot - 1}\nicon={settings.icon}\niconalt=\n"
        f"description={settings.description}\ndate={date}\n"
    )
    ini = File(f"slot_{slot}.ini", metadata.encode())
    binary = File(f"slot_{slot}.bin", gzip.compress(data, mtime=0))
    if binary.metadata.size > FLASH_LIMIT:
        raise ValueError("compressed program exceeds the 3 MiB flash file limit")

    transfer = Transfer(connection)
    await connection.stop_program()
    await transfer.write(ini, verify=False)
    await transfer.write(binary, settings.after, verify=False)


def _read_binary(binary: Path) -> bytes:
    data = binary.read_bytes()
    if not data:
        raise ValueError(f"empty program binary: {binary}")
    return data
