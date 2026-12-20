"""V5 serial packet framing, reply validation, and retries.

Requests start with C9 36 B8 47 and a command byte. Extended commands (0x56) carry their own command
byte, a length and a CRC16; replies start with AA 55 and, for extended commands, an ACK byte.
"""

import asyncio
import binascii
from collections.abc import Generator, Iterable
from contextlib import contextmanager
from enum import IntEnum

REQUEST_HEADER = bytes([0xC9, 0x36, 0xB8, 0x47])
REPLY_HEADER = bytes([0xAA, 0x55])
EXTENDED = 0x56
ACK = 0x76
NACKS = {
    0x00: "packet timed out",
    0x01: "internal write error",
    0xFF: "general error",
    0xCE: "CRC error in the request",
    0xD0: "invalid packet length",
    0xD1: "transfer too large",
    0xD2: "program CRC error",
    0xD3: "program file error",
    0xD4: "transfer not initialized",
    0xD5: "initialization invalid for this function",
    0xD6: "data not a multiple of 4 bytes",
    0xD7: "packet address does not match",
    0xD8: "downloaded size does not match",
    0xD9: "directory does not exist",
    0xDA: "user file limit reached",
    0xDB: "file exists",
    0xDC: "filesystem full",
}


class V5Error(Exception):
    pass


def crc16(data: bytes) -> int:
    return binascii.crc_hqx(data, 0)


def encode_extended(command: int, payload: bytes) -> bytes:
    length = len(payload)
    length_bytes = bytes([0x80 | length >> 8, length & 0xFF]) if length >= 0x80 else bytes([length])
    packet = REQUEST_HEADER + bytes([EXTENDED, command]) + length_bytes + payload
    return packet + crc16(packet).to_bytes(2, "big")


class Transport:
    """Exchange V5 packets over an open serial port. The caller manages the port's lifetime.

    simple() and extended() discard buffered replies before each attempt and retry
    on receive errors such as timeouts and CRC failures. A NACK ends the exchange.

    pipeline() keeps multiple requests in flight. The caller handles recovery
    because acknowledgments do not identify individual requests.
    """

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
                 timeout: float = 0.1, attempts: int = 3):
        self._reader = reader
        self._writer = writer
        self.timeout = timeout
        if attempts < 1:
            raise ValueError("attempts must be positive")
        self.attempts = attempts

    @contextmanager
    def timing(self, timeout: float, attempts: int | None = None) -> Generator[None, None, None]:
        """Temporarily adjust reply timing on this port."""
        if attempts is not None and attempts < 1:
            raise ValueError("attempts must be positive")

        previous = self.timeout, self.attempts

        self.timeout = timeout
        if attempts is not None:
            self.attempts = attempts

        try:
            yield
        finally:
            self.timeout, self.attempts = previous

    async def simple(self, command: IntEnum, timeout: float | None = None) -> bytes:
        """Send a simple command and wait for its reply."""
        return await self._transact(command, REQUEST_HEADER + bytes([command]), command, timeout)

    async def extended(self, command: IntEnum, payload: bytes = b"", timeout: float | None = None) -> bytes:
        """Send an extended command, wait for acknowledgment, and return the reply data."""
        reply = await self._transact(command, encode_extended(command, payload), EXTENDED, timeout)
        return self._check_reply(command, reply)

    async def pipeline(self, command: IntEnum, payloads: Iterable[bytes], *, depth: int) -> None:
        """Send an ACK-only extended command for each payload, with at most depth replies outstanding.

        Wait for every acknowledgment before returning. Stop on the first error without retrying.
        """
        if depth < 1:
            raise ValueError("pipeline depth must be positive")

        async def receive_ack() -> None:
            reply = await self._receive(EXTENDED, self.timeout)
            if self._check_reply(command, reply):
                raise V5Error(f"{command.name} returned unexpected data")

        pending = 0
        for payload in payloads:
            if pending == depth:
                await receive_ack()
                pending -= 1
            await self._write(encode_extended(command, payload))
            pending += 1

        for _ in range(pending):
            await receive_ack()

    @staticmethod
    def _check_reply(command: IntEnum, reply: bytes) -> bytes:
        if len(reply) < 4:
            raise V5Error("incomplete extended reply")

        if reply[0] != command:
            raise V5Error(f"reply to command {reply[0]:#04x} instead of {command:#04x}")

        if reply[1] != ACK:
            raise V5Error(f"{command.name} failed: {NACKS.get(reply[1], f'error {reply[1]:#04x}')}")

        return reply[2:-2]

    async def _transact(self, command: IntEnum, request: bytes, reply_command: int, timeout: float | None) -> bytes:
        last_error = None
        for _ in range(self.attempts):
            await self._discard_pending()
            await self._write(request)

            try:
                return await self._receive(reply_command, timeout or self.timeout)
            except V5Error as error:
                last_error = error

        raise V5Error(f"{command.name} failed after {self.attempts} attempts: {last_error}") from last_error

    async def _receive(self, expected_command: int, timeout: float) -> bytes:
        try:
            async with asyncio.timeout(timeout):
                await self._reader.readuntil(REPLY_HEADER)
                raw = REPLY_HEADER + await self._reader.readexactly(2)
                length = raw[3]
                if raw[2] == EXTENDED and length & 0x80:
                    raw += await self._reader.readexactly(1)
                    length = (length & 0x7F) << 8 | raw[4]
                payload = await self._reader.readexactly(length)
        except TimeoutError as error:
            raise V5Error(f"no complete reply within {timeout:g} s") from error
        except asyncio.IncompleteReadError as error:
            raise V5Error("serial connection closed during reply") from error
        except asyncio.LimitOverrunError as error:
            raise V5Error("reply header not found") from error

        if raw[2] != expected_command:
            raise V5Error(f"reply to command {raw[2]:#04x} instead of {expected_command:#04x}")

        if expected_command == EXTENDED and crc16(raw + payload) != 0:
            raise V5Error("reply failed its CRC check")

        return payload

    async def _write(self, data: bytes) -> None:
        self._writer.write(data)
        await self._writer.drain()

    async def _discard_pending(self) -> None:
        try:
            # A zero timeout allows buffered reads but cancels the first blocking read.
            async with asyncio.timeout(0):
                while await self._reader.read(65536):
                    pass
        except TimeoutError:
            pass
