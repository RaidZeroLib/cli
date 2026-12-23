"""Build a registered program or upload an existing image directly."""

import argparse
import asyncio
import gzip
import logging
import os
from contextlib import AsyncExitStack, nullcontext
from dataclasses import dataclass, fields, replace
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Self

import v5_patch
from rich.text import Text

from pixi_v5 import build, ports, v5
from pixi_v5.program import Program, UploadMode, UploadSettings
from pixi_v5.protocol import FLASH_LIMIT, AfterUpload, FileMetadata, Icon
from pixi_v5.transfer import File, Transfer
from pixi_v5.ui import console

# For patches up to 8 KiB, switching radio channels costs more time than it saves.
MAX_PIT_PATCH_BYTES = 8 * 1024


def add_parser(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser("upload", help="upload a program to a V5 brain")

    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("program", nargs="?", help="registered program to build and upload")
    source.add_argument(
        "--file", type=Path, metavar="PROGRAM.bin",
        help="upload an existing binary without building",
    )

    parser.add_argument(
        "--mode", type=UploadMode, choices=list(UploadMode),
        help="automatically patch, upload a standalone binary, or replace the patch base",
    )
    build.add_definitions(parser)

    parser.add_argument("--slot", type=int, choices=range(1, 9), metavar="1-8")
    parser.add_argument("--name", help="display name on the brain")
    parser.add_argument("--description", help="description on the brain")

    icons = ",".join(icon.name.lower() for icon in Icon)
    actions = ",".join(action.name.lower() for action in AfterUpload)
    parser.add_argument("--icon", type=Icon.parse, metavar=f"{{{icons}}}")
    parser.add_argument(
        "--after", type=AfterUpload.parse, metavar=f"{{{actions}}}",
        help="action after upload",
    )

    parser.add_argument("--device", help="select a V5 Brain or Controller by serial port")
    parser.set_defaults(run=run)


async def run(args: argparse.Namespace) -> int:
    options = {field.name for field in fields(UploadSettings)}
    overrides = {key: value for key, value in vars(args).items() if key in options and value is not None}

    async with AsyncExitStack() as resources:
        if args.file is not None:
            binary = args.file
            settings = replace(UploadSettings(name=binary.stem), **overrides)
            data = _read_binary(binary)

            device = ports.find_device(args.device)
            connection = await resources.enter_async_context(device.connect())
            slot, base = await _inspect_slot(connection, settings)
        else:
            program = Program.load(args.program)
            binary = program.binary
            settings = replace(program.upload, **overrides)

            device = ports.find_device(args.device)

            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(build.build(program, args.definitions))

                connection = await resources.enter_async_context(device.connect())
                slot, base = await _inspect_slot(connection, settings)

                if settings.mode == UploadMode.REFRESH or base is None:
                    await resources.enter_async_context(connection.download_channel())

            data = _read_binary(binary)

        console.print("Uploading", Text(binary.name, "identifier"), f"to slot {settings.slot} via",
                      Text(device.system, "secondary"), soft_wrap=True)
        await _upload(connection, settings, data, slot, base)

    console.print(Text("Uploaded", "success"), Text(settings.name, "identifier"), f"to slot {settings.slot}",
                  soft_wrap=True)
    return 0


@dataclass(frozen=True)
class Slot:
    """Files currently installed in one brain slot."""

    brain_id: int
    number: int
    binary: FileMetadata | None
    linked: FileMetadata | None
    ini: FileMetadata | None


@dataclass(frozen=True)
class CachedBase:
    original: bytes
    date: str

    @staticmethod
    def _path(slot: Slot) -> Path:
        root = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
        return root / "pixi-v5" / f"{slot.brain_id:08x}" / f"slot_{slot.number}.base"

    @classmethod
    def load(cls, slot: Slot) -> Self | None:
        """Return the cached original only if its linked image matches the brain."""
        binary = slot.binary
        if not binary or not binary.link or binary.address != v5_patch.PATCH_ADDRESS:
            return None
        if binary.link not in _base_names(slot.number):
            return None

        try:
            header, image = cls._path(slot).read_bytes().split(b"\n", 1)
            date = datetime.fromisoformat(header.decode("ascii")).isoformat()
            linked = File(binary.link, v5_patch.linked_image(image))
        except (ValueError, OSError):
            return None

        return cls(image, date) if linked.metadata == slot.linked else None

    def save(self, slot: Slot) -> None:
        cache = self._path(slot)
        temp_path = None

        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=cache.parent, delete=False) as temp:
                temp_path = Path(temp.name)
                temp.write(self.date.encode("ascii") + b"\n" + self.original)
            temp_path.replace(cache)
        except OSError as error:
            logging.warning("Could not cache upload base: %s", error)
            if temp_path:
                temp_path.unlink(missing_ok=True)


async def _inspect_slot(
    connection: v5.Connection,
    settings: UploadSettings,
) -> tuple[Slot | None, CachedBase | None]:
    if settings.mode == UploadMode.DIRECT:
        return None, None

    brain_id = (await connection.system_status()).brain_id
    if not brain_id:
        return None, None

    number = settings.slot
    binary = await connection.file_metadata(f"slot_{number}.bin")
    linked = await connection.file_metadata(binary.link) if binary and binary.link else None
    ini = await connection.file_metadata(f"slot_{number}.ini") if binary else None

    slot = Slot(brain_id, number, binary, linked, ini)
    return slot, CachedBase.load(slot)


def _prepare_binary(
    settings: UploadSettings,
    image: bytes,
    slot: Slot | None,
    base: CachedBase | None,
) -> tuple[File, File | None]:
    """Return the slot binary and any new base that must be installed first."""
    name = f"slot_{settings.slot}.bin"

    if slot and v5_patch.compatible(image):
        if base and slot.linked and settings.mode == UploadMode.AUTO:
            patch = v5_patch.patch(base.original, image)
            if patch and len(patch) < len(gzip.compress(image, 9, mtime=0)):
                return File(name, patch, v5_patch.PATCH_ADDRESS, slot.linked.name), None

        linked = v5_patch.linked_image(image)
        patch = v5_patch.patch(image, image)
        if patch and len(linked) <= FLASH_LIMIT:
            first, second = _base_names(settings.slot)
            link = second if slot.binary and slot.binary.link == first else first
            return File(name, patch, v5_patch.PATCH_ADDRESS, link), File(link, linked)

    if settings.mode == UploadMode.REFRESH:
        raise ValueError("cannot establish a patch base for this image or Brain. Use --mode direct")

    compressed = gzip.compress(image, mtime=0)
    if len(compressed) > FLASH_LIMIT:
        raise ValueError("compressed program exceeds the 3 MiB flash file limit")

    return File(name, compressed), None


async def _upload(
    connection: v5.Connection,
    settings: UploadSettings,
    data: bytes,
    slot: Slot | None,
    base: CachedBase | None,
) -> None:
    binary, new_base = _prepare_binary(settings, data, slot, base)
    differential = binary.metadata.link is not None

    date = base.date if differential and base else datetime.now().isoformat()
    ini = _program_ini(settings, date)

    # The run screen is a FILE_EXIT action. PROGRAM supports only run and stop.
    full_upload = new_base is not None or not differential
    unchanged = slot and slot.binary == binary.metadata
    write_binary = full_upload or settings.after == AfterUpload.SCREEN or not unchanged

    switch_late = not connection.on_download_channel and (
        full_upload or (write_binary and binary.metadata.size > MAX_PIT_PATCH_BYTES)
    )

    transfer = Transfer(connection)
    async with connection.download_channel() if switch_late else nullcontext():
        await connection.stop_program()

        if new_base:
            console.print("Installing base", Text(f"({new_base.metadata.size:,} bytes)", "secondary"))
            await transfer.write(new_base)

        if not differential or not slot or slot.ini != ini.metadata:
            await transfer.write(ini, verify=differential)

        if write_binary:
            if differential:
                console.print("Uploading patch", Text(f"({binary.metadata.size:,} bytes)", "secondary"))
            await transfer.write(binary, settings.after, verify=differential)
        elif settings.after == AfterUpload.RUN:
            await connection.run_program(settings.slot)

    if new_base and slot:
        CachedBase(data, date).save(slot)


def _base_names(slot: int) -> tuple[str, str]:
    # Alternate between two reserved names so a refresh never overwrites the active base.
    return f"v5patch{slot}a.bin", f"v5patch{slot}b.bin"


def _program_ini(settings: UploadSettings, date: str) -> File:
    slot = settings.slot
    metadata = (
        "[project]\nide=pixi-v5\n"
        f"[program]\nname={settings.name}\nslot={slot - 1}\nicon={settings.icon}\niconalt=\n"
        f"description={settings.description}\ndate={date}\n"
    )
    return File(f"slot_{slot}.ini", metadata.encode())


def _read_binary(binary: Path) -> bytes:
    data = binary.read_bytes()
    if not data:
        raise ValueError(f"empty program binary: {binary}")
    return data
