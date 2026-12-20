"""V5 device commands, radio management, and program transfers."""

import asyncio
import gzip
import logging
import struct
import time
from collections.abc import AsyncGenerator, Iterator
from contextlib import asynccontextmanager, suppress
from datetime import datetime
from enum import IntEnum
from functools import cache

from pixi_v5.transport import Transport, V5Error as V5Error

PROGRAM_ADDRESS = 0x03800000
PROGRAM_STOP = 0x80
STDIO_CHANNEL = 1
MAX_DISPLAY_NAME_LENGTH = 23

FILE_UPLOAD = 1
FLASH = 1
USER_VENDOR = 1
FILE_OVERWRITE = 1
FILE_VERSION = bytes((1, 0, 0, 0))  # major, minor, build, beta
VEX_EPOCH = 946684800  # 2000-01-01 00:00 UTC
MAX_CHUNK_SIZE = 4096

PRODUCT_FIELDS = struct.Struct("<5xBB")  # Product and flags after the version fields.
RADIO_STATUS = struct.Struct("<BHhBB")  # Device, quality, strength, channel, timeslot.
PAIRED_FLAG = 0x02
RADIO_CONTROL = 1
DOWNLOAD_CHANNEL = 5

# Radio timing in seconds.
WIRELESS_TIMEOUT = 2.0
RADIO_SWITCH_TIMEOUT = 8.0
RADIO_POLL_INTERVAL = 0.25
RADIO_PROBE_TIMEOUT = 0.25
ACK_DRAIN_DELAY = 0.5

# Three 168-byte writes fit the controller's 512-byte window. From empirical testing we found that this improved
# throughput by around 40%. Four outstanding 128-byte writes consistently triggered request CRC errors on hardware.
WIRELESS_CHUNK = 168
WIRELESS_DEPTH = 3


class Command(IntEnum):
    RADIO = 0x10
    FILE_INIT = 0x11
    FILE_EXIT = 0x12
    FILE_WRITE = 0x13
    PROGRAM = 0x18
    RADIO_STATUS = 0x26
    USER_OUTPUT = 0x27
    PRODUCT = 0xA4


class Product(IntEnum):
    BRAIN = 0x10
    CONTROLLER = 0x11


class AfterUpload(IntEnum):
    NONE = 0
    RUN = 1
    SCREEN = 3


@cache
def _crc32_table() -> list[int]:
    table = []
    for byte in range(256):
        crc = byte << 24
        for _ in range(8):
            crc = ((crc << 1) ^ 0x04C11DB7 if crc & 0x80000000 else crc << 1) & 0xFFFFFFFF
        table.append(crc)
    return table


def crc32(data: bytes) -> int:
    """CRC-32 with polynomial 04C11DB7, not reflected, initial value and final XOR 0."""
    table = _crc32_table()
    crc = 0
    for byte in data:
        crc = ((crc << 8) & 0xFFFFFFFF) ^ table[(crc >> 24) ^ byte]
    return crc


def _chunk_payloads(data: bytes, size: int) -> Iterator[bytes]:
    for offset in range(0, len(data), size):
        part = data[offset:offset + size]
        yield struct.pack("<I", PROGRAM_ADDRESS + offset) + part + bytes(-len(part) % 4)


class Connection:
    """A V5 brain or controller. Concurrent commands are not supported."""

    def __init__(self, transport: Transport):
        self._transport = transport
        self._wireless = False

    async def product(self) -> tuple[Product, bool]:
        """Return the product type and whether the controller is paired with a brain."""
        reply = await self._transport.simple(Command.PRODUCT)
        if len(reply) < PRODUCT_FIELDS.size:
            raise V5Error("incomplete product reply")
        product, flags = PRODUCT_FIELDS.unpack_from(reply)
        return Product(product), bool(flags & PAIRED_FLAG)

    async def radio_channel(self) -> int:
        """Return the current radio channel number."""
        status = await self._transport.extended(Command.RADIO_STATUS)
        if len(status) < RADIO_STATUS.size:
            raise V5Error("incomplete radio status")
        _, _, _, channel, _ = RADIO_STATUS.unpack_from(status)
        return channel

    async def switch_radio(self, download: bool) -> None:
        """Request download or pit mode without waiting for the radio to reconnect."""
        await self._transport.extended(Command.RADIO, struct.pack("<2B", RADIO_CONTROL, int(download)))

    @asynccontextmanager
    async def download_channel(self) -> AsyncGenerator[None, None]:
        """Temporarily enable the download channel and pipelined writes for a paired controller."""
        if self._wireless:
            yield
            return

        product, paired = await self.product()
        if product != Product.CONTROLLER:
            yield
            return
        if not paired:
            raise V5Error("the controller is not connected to a brain")

        with self._transport.timing(timeout=WIRELESS_TIMEOUT):
            needs_switch = await self.radio_channel() != DOWNLOAD_CHANNEL
            try:
                if needs_switch:
                    await self.switch_radio(download=True)
                    await self._wait_for_download_channel()
                self._wireless = True
                yield
            finally:
                self._wireless = False
                if needs_switch:
                    try:
                        await self.switch_radio(download=False)
                    except (V5Error, OSError) as error:
                        logging.getLogger(__name__).warning("Could not restore the pit channel: %s", error)

    async def stop_program(self) -> None:
        """Stop the program running on the brain."""
        await self._transport.extended(Command.PROGRAM, struct.pack("<2B24s", USER_VENDOR, PROGRAM_STOP, b""))

    async def write_file(self, name: str, data: bytes, kind: str, after: AfterUpload = AfterUpload.NONE) -> None:
        """Write a file to the brain's flash and perform the requested action on completion."""
        window = await self._begin_file(name, data, kind)
        if self._wireless and window >= WIRELESS_CHUNK * WIRELESS_DEPTH and len(data) > window:
            try:
                chunks = _chunk_payloads(data, WIRELESS_CHUNK)
                await self._transport.pipeline(Command.FILE_WRITE, chunks, depth=WIRELESS_DEPTH)
            except V5Error:
                # ACKs carry no address, so retry the entire file once with sequential writes.
                await self._abort_transfer()
                window = await self._begin_file(name, data, kind)
                await self._write_sequential(data, window)
        else:
            await self._write_sequential(data, window)
        await self._finish_file(after, len(data))

    async def read_user_output(self) -> bytes:
        """Read program output relayed by the controller. For wired brains, use the user port."""
        reply = await self._transport.extended(Command.USER_OUTPUT, struct.pack("<2B", STDIO_CHANNEL, 64))
        return reply[1:]  # Skip the echoed channel ID.

    async def _wait_for_download_channel(self) -> None:
        # Pairing can be reported several seconds before the download channel is ready.
        try:
            async with asyncio.timeout(RADIO_SWITCH_TIMEOUT):
                with self._transport.timing(timeout=RADIO_PROBE_TIMEOUT, attempts=1):
                    while True:
                        await asyncio.sleep(RADIO_POLL_INTERVAL)
                        # The radio goes silent while switching channels.
                        with suppress(V5Error):
                            if await self.radio_channel() == DOWNLOAD_CHANNEL:
                                return
        except TimeoutError as error:
            raise V5Error("the controller did not reconnect on the download channel") from error

    async def _begin_file(self, name: str, data: bytes, kind: str) -> int:
        timestamp = int(time.time()) - VEX_EPOCH
        start = struct.pack(
            "<4B3I4si4s24s",
            FILE_UPLOAD, FLASH, USER_VENDOR, FILE_OVERWRITE,
            len(data), PROGRAM_ADDRESS, crc32(data),
            kind.encode(), timestamp, FILE_VERSION, name.encode(),
        )
        reply = await self._transport.extended(Command.FILE_INIT, start, timeout=self._transport.timeout * 5)
        if len(reply) != struct.calcsize("<H2I"):
            raise V5Error("invalid file transfer reply")
        window, _, _ = struct.unpack("<H2I", reply)
        chunk = min(window, MAX_CHUNK_SIZE) // 4 * 4
        if not chunk:
            raise V5Error(f"invalid transfer window: {window}")
        return chunk

    async def _write_sequential(self, data: bytes, window: int) -> None:
        for payload in _chunk_payloads(data, window):
            await self._transport.extended(Command.FILE_WRITE, payload)

    async def _abort_transfer(self) -> None:
        # Allow several radio round trips for outstanding replies before FILE_EXIT clears the buffer.
        await asyncio.sleep(ACK_DRAIN_DELAY)
        with suppress(V5Error):  # The brain may already have aborted the transfer.
            await self._transport.extended(Command.FILE_EXIT, bytes([AfterUpload.NONE]))

    async def _finish_file(self, after: AfterUpload, length: int) -> None:
        # Budget one second per 200,000 bytes for flash writes, with a one-second minimum.
        await self._transport.extended(Command.FILE_EXIT, bytes([after]), timeout=max(length / 200_000, 1.0))


def program_ini(name: str, slot: int, description: str, icon: str, ide: str) -> str:
    """How the brain lists the program. ide names the platform it was made with."""
    return (
        f"[project]\nide={ide}\n"
        f"[program]\nname={name}\nslot={slot - 1}\nicon={icon}\niconalt=\n"
        f"description={description}\ndate={datetime.now().isoformat()}\n"
    )


async def upload_program(
    connection: Connection,
    binary: bytes,
    slot: int,
    name: str,
    *,
    ide: str,
    icon: str,
    description: str = "",
    after: AfterUpload = AfterUpload.SCREEN,
) -> str:
    """Upload on the current channel and return the name written to the brain."""
    display_name = name[:MAX_DISPLAY_NAME_LENGTH]
    metadata = program_ini(display_name, slot, description, icon, ide).encode()
    compressed = gzip.compress(binary, mtime=0)

    await connection.stop_program()
    await connection.write_file(f"slot_{slot}.ini", metadata, "ini")
    await connection.write_file(f"slot_{slot}.bin", compressed, "bin", after)

    return display_name
