"""V5 protocol commands and radio management."""

import asyncio
import logging
import struct
import time
from collections.abc import AsyncGenerator, Iterable
from contextlib import asynccontextmanager, suppress
from dataclasses import replace
from functools import cache

from pixi_v5.protocol import (
    AfterUpload, Command, CommunicationError, CompetitionMode, ControllerCommand,
    FileControlGroup, FileInitReply, FileMetadata, FileVendor, Nack, NackCode, ProductFlags, ProductInfo, ProgramAction,
    ProgramSlot, RadioRequest, SystemFlags, SystemInfo, SystemStatus, V5Error,
)
from pixi_v5.transport import Transport

VEX_EPOCH = 946684800  # 2000-01-01 00:00 UTC

# Radio timing in seconds.
RADIO_SWITCH_TIMEOUT = 8.0
RADIO_POLL_INTERVAL = 0.25
RADIO_PROBE_TIMEOUT = 0.25

MAX_USER_DATA = 224  # bytes of program input per packet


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


class Connection:
    """A V5 brain or controller. Concurrent commands are not supported."""

    def __init__(self, transport: Transport):
        self._transport = transport
        self._flags: SystemFlags | None = None

    async def initialize_radio(self) -> None:
        """Check the controller link and remember the flags for wireless transfers."""
        info = await self.product()
        if not info.connected:
            raise V5Error("the controller is not connected to a brain")
        self._flags = None if ProductFlags.TETHERED in info.flags else (await self.system_info()).flags

    async def product(self) -> ProductInfo:
        """Read the product type and controller connection flags."""
        reply = await self._transport.simple(Command.PRODUCT)
        return ProductInfo.decode(reply)

    async def system_info(self) -> SystemInfo:
        """Read system flags, battery levels, radio quality and the current program ID."""
        reply = await self._transport.extended(Command.SYSTEM_FLAGS)
        return SystemInfo.decode(reply)

    async def system_status(self) -> SystemStatus:
        """Read the Brain ID and competition flags when available."""
        reply = await self._transport.extended(Command.SYSTEM_STATUS)
        return SystemStatus.decode(reply)

    async def set_competition_mode(self, mode: CompetitionMode) -> None:
        """Request a controller override with the display timer set to zero."""
        reply = await self._transport.extended(ControllerCommand.COMPETITION_CONTROL, struct.pack("<BI", mode, 0))
        if reply != bytes([mode]):
            raise CommunicationError("controller did not confirm the requested mode")

    async def release_competition_control(self) -> None:
        """Clear the override. A running program may immediately resume driver control."""
        reply = await self._transport.extended(ControllerCommand.COMPETITION_CONTROL, bytes(5))
        if reply:
            raise CommunicationError("controller did not confirm release")

    async def switch_radio(self, request: RadioRequest) -> None:
        """Request download or pit mode without waiting for the radio to reconnect."""
        await self._transport.extended(Command.FILE_CONTROL, bytes([FileControlGroup.RADIO, request]))

    @property
    def on_download_channel(self) -> bool:
        """Whether this session has confirmed the controller's download channel."""
        return self._flags is not None and SystemFlags.DOWNLOAD in self._flags

    @asynccontextmanager
    async def download_channel(self) -> AsyncGenerator[None, None]:
        """Switch a controller to download mode and restore pit mode if we switched."""
        if self._flags is None or self.on_download_channel:
            yield
            return

        previous = self._flags
        try:
            await self.switch_radio(RadioRequest.DOWNLOAD)
            self._flags = await self._wait_for_download_channel()
            yield
        finally:
            self._flags = previous
            try:
                await self.switch_radio(RadioRequest.PIT)
            except (V5Error, OSError) as error:
                logging.getLogger(__name__).warning("Could not restore the pit channel: %s", error)

    async def file_metadata(self, name: str) -> FileMetadata | None:
        """Read file identity, including the linked base for a slot binary."""
        query = struct.pack("<BB24s", FileVendor.USER, 0, name.encode())
        try:
            reply = await self._transport.extended(Command.FILE_INFO, query)
        except Nack as error:
            if error.code == NackCode.FILE_ERROR:  # Missing user file on VEXos.
                return None
            raise

        return FileMetadata.decode(name, reply)

    async def exchange_user_data(self, data: bytes = b"") -> bytes:
        """Send up to MAX_USER_DATA bytes to the program through the controller and return its pending output."""
        # Don't retry input: if only the reply was lost, the program would receive it twice.
        attempts = 1 if data else None
        with self._transport.timing(self._transport.timeout, attempts):
            reply = await self._transport.extended(Command.USER_FIFO, bytes([1, len(data)]) + data)
        if not reply or reply[0] != 1:
            raise CommunicationError("unexpected user serial channel")
        return reply[1:]

    async def slots(self) -> list[ProgramSlot]:
        """List installed programs in slot order, skipping empty slots."""
        first = await self._transport.extended(Command.SLOTS_1_TO_4)
        second = await self._transport.extended(Command.SLOTS_5_TO_8)
        if not first or not second:
            raise V5Error("missing slot occupancy")

        # Both replies include the occupancy mask for all eight slots.
        lower = ProgramSlot.decode(first[0], first[1:])
        upper = ProgramSlot.decode(second[0] >> 4, second[1:])
        return lower + [replace(entry, slot=entry.slot + 4) for entry in upper]

    async def run_program(self, slot: int) -> None:
        """Launch a previously verified slot without rewriting its files."""
        name = f"slot_{slot}.bin".encode()
        payload = struct.pack("<2B24s", FileVendor.USER, ProgramAction.RUN, name)
        await self._transport.extended(Command.PROGRAM, payload)

    async def stop_program(self) -> None:
        """Stop the program running on the brain."""
        payload = struct.pack("<2B24s", FileVendor.USER, ProgramAction.STOP, b"")
        await self._transport.extended(Command.PROGRAM, payload)

    async def file_init(self, metadata: FileMetadata) -> FileInitReply:
        """Start a flash upload and return the device's transfer parameters."""
        timestamp = int(time.time()) - VEX_EPOCH
        start = metadata.encode_upload(timestamp)
        reply = await self._transport.extended(Command.FILE_INIT, start, timeout=self._transport.timeout * 5)
        return FileInitReply.decode(reply)

    async def file_link(self, name: str) -> None:
        """Link the open file to an existing user file."""
        payload = struct.pack("<BB24s", FileVendor.USER, 0, name.encode())
        await self._transport.extended(Command.FILE_LINK, payload)

    async def file_write(self, chunks: Iterable[tuple[int, bytes]], *, depth: int = 1) -> None:
        """Send addressed chunks with the requested number of outstanding writes."""
        payloads = (struct.pack("<I", address) + data + bytes(-len(data) % 4) for address, data in chunks)
        if depth == 1:
            for payload in payloads:
                await self._transport.extended(Command.FILE_WRITE, payload)
        else:
            await self._transport.pipeline(Command.FILE_WRITE, payloads, depth=depth)

    async def file_exit(self, after: AfterUpload = AfterUpload.NONE, *, length: int = 0) -> None:
        """Close the current file and optionally launch it or show its run screen."""
        # Budget one second per 200,000 bytes for flash writes, with a one-second minimum.
        await self._transport.extended(Command.FILE_EXIT, bytes([after]), timeout=max(length / 200_000, 1.0))

    async def _wait_for_download_channel(self) -> SystemFlags:
        # Pairing can be reported several seconds before the download channel is ready.
        try:
            async with asyncio.timeout(RADIO_SWITCH_TIMEOUT):
                with self._transport.timing(timeout=RADIO_PROBE_TIMEOUT, attempts=1):
                    while True:
                        await asyncio.sleep(RADIO_POLL_INTERVAL)
                        # The radio goes silent while switching channels.
                        with suppress(CommunicationError):
                            flags = (await self.system_info()).flags
                            if SystemFlags.DOWNLOAD in flags:
                                return flags
        except TimeoutError as error:
            raise V5Error("the controller did not reconnect on the download channel") from error
