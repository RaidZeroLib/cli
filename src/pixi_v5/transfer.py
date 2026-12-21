"""Write and verify individual Brain files over an existing V5 connection."""

import asyncio
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass

from . import v5
from .protocol import (
    FLASH_LIMIT, PROGRAM_ADDRESS, AfterUpload, CommunicationError, FileMetadata, Nack, NackCode, V5Error,
)

MAX_CHUNK_SIZE = 4096
ACK_DRAIN_DELAY = 0.5

# Three 168-byte writes fit the controller's 512-byte window. Four outstanding
# 128-byte writes consistently triggered request CRC errors on hardware.
WIRELESS_CHUNK = 168
WIRELESS_DEPTH = 3


@dataclass(frozen=True, init=False)
class File:
    metadata: FileMetadata
    data: bytes

    def __init__(self, name: str, data: bytes, address: int = PROGRAM_ADDRESS, link: str | None = None):
        data = bytes(data)
        metadata = FileMetadata(name=name, size=len(data), address=address, crc=v5.crc32(data), link=link)
        object.__setattr__(self, "metadata", metadata)
        object.__setattr__(self, "data", data)

    def chunks(self, size: int) -> Iterator[tuple[int, bytes]]:
        for offset in range(0, self.metadata.size, size):
            yield self.metadata.address + offset, self.data[offset:offset + size]


class Transfer:
    """Transfer files serially on a connection owned by the caller."""

    def __init__(self, connection: v5.Connection):
        self.connection = connection

    async def write(self, file: File, after: AfterUpload = AfterUpload.NONE, *, verify: bool = True) -> None:
        """Write one file, optionally checking the stored metadata against the local file."""
        metadata = file.metadata
        if metadata.size > FLASH_LIMIT:
            raise ValueError(f"{metadata.name} exceeds the 3 MiB flash file limit")

        window = await self._begin(metadata)
        if (self.connection.on_download_channel and window >= WIRELESS_CHUNK * WIRELESS_DEPTH
                and metadata.size > window):
            try:
                await self._write_chunks(file, WIRELESS_CHUNK, depth=WIRELESS_DEPTH)
            except (CommunicationError, Nack) as error:
                if isinstance(error, Nack) and error.code != NackCode.REQUEST_CRC:
                    raise
                # ACKs carry no address, so restart the file once with sequential writes.
                window = await self._begin(metadata)
                await self._write_chunks(file, window)
        else:
            await self._write_chunks(file, window)

        await self.connection.file_exit(after, length=metadata.size)
        if verify and await self.connection.file_metadata(metadata.name) != metadata:
            raise V5Error(f"verification failed for {metadata.name}")

    async def _begin(self, metadata: FileMetadata) -> int:
        reply = await self.connection.file_init(metadata)
        window = reply.window_size
        chunk = min(window, MAX_CHUNK_SIZE)
        try:
            if not chunk:
                raise V5Error(f"invalid transfer window: {window}")
            if metadata.link:
                await self.connection.file_link(metadata.link)
            return chunk
        except (V5Error, OSError, asyncio.CancelledError):
            await self._abort()
            raise

    async def _write_chunks(self, file: File, size: int, *, depth: int = 1) -> None:
        try:
            await self.connection.file_write(file.chunks(size), depth=depth)
        except (V5Error, OSError, asyncio.CancelledError):
            if depth > 1:
                await asyncio.sleep(ACK_DRAIN_DELAY)
            await self._abort()
            raise

    async def _abort(self) -> None:
        with suppress(V5Error, OSError):
            await self.connection.file_exit()
