"""Robot output and serial input. Local commands exist only in the interactive UI."""

import argparse
import asyncio
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import ExitStack, aclosing
from pathlib import Path
from time import monotonic
from typing import BinaryIO, TextIO

import serial_asyncio

from pixi_v5 import ports
from pixi_v5.field import FieldControl, field_control
from pixi_v5.protocol import V5Error


def add_parser(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser("dashboard", help="interactive output, field control and uploads")
    parser.add_argument("--device", help="select a V5 Brain or Controller by serial port")
    parser.add_argument("--headless", action="store_true", help="stream output without the interactive interface")
    parser.add_argument("--no-mouse", action="store_true", help="leave mouse selection to the terminal emulator")
    parser.add_argument("--raw", action="store_true", help="show hex alongside output or stream raw bytes when headless")
    parser.add_argument("--output", type=Path, help="append received program output to a file")
    parser.add_argument("--log", type=Path, help="append timestamped program output, sent lines and session events")
    parser.set_defaults(run=run)


async def run(args: argparse.Namespace) -> int:
    terminal = Terminal(ports.find_device(args.device))
    with ExitStack() as files:
        if args.output:
            terminal.recording = files.enter_context(args.output.open("ab"))
            terminal.record_raw = args.raw
        if args.log:
            if args.output and args.log.exists() and args.output.samefile(args.log):
                raise ValueError("--output and --log must use different files")
            terminal.session = files.enter_context(args.log.open("a", encoding="utf-8", buffering=1))

        try:
            if args.headless or not sys.stdout.isatty():
                async with aclosing(terminal.receive()) as chunks:
                    async for data in chunks:
                        for stream, payload in terminal.decode(data, args.raw):
                            output = sys.stderr if stream == b"serr" else sys.stdout
                            output.buffer.write(payload)
                            output.flush()
            else:
                from pixi_v5.dashboard_ui import TerminalApp

                await TerminalApp(terminal, args.raw).run_async(mouse=not args.no_mouse)
        except (OSError, V5Error) as error:
            terminal.event(f"Disconnected · {error}")
            raise
        finally:
            terminal.event("Session ended")
    return 0


def decode_frame(frame: bytes) -> bytes:
    """Decode one zero-delimited PROS COBS frame, ignoring malformed packets."""
    out = bytearray()
    index = 0
    while index < len(frame):
        code = frame[index]
        if not code or index + code > len(frame):
            return b""
        out.extend(frame[index + 1:index + code])
        index += code
        if code < 255 and index < len(frame):
            out.append(0)
    return bytes(out)


class Terminal:
    def __init__(self, device: ports.Device):
        self.device = device
        self.writer: asyncio.StreamWriter | None = None
        self.started = monotonic()
        self.session: TextIO | None = None
        self.recording: BinaryIO | None = None
        self.record_raw = False
        self.field: FieldControl | None = None
        self.closing = False
        self.pending = b""
        self.discarding = False

    def timestamp(self) -> str:
        elapsed = monotonic() - self.started
        return f"{int(elapsed // 60)}:{elapsed % 60:06.3f}"

    def log(self, text: str) -> None:
        if self.session:
            for line in text.splitlines() or [""]:
                self.session.write(f"{self.timestamp()} {line}\n")

    def event(self, message: str) -> None:
        self.log(f"── {message} ──")

    async def receive(
        self, poll_field: Callable[[FieldControl], Awaitable[None]] | None = None
    ) -> AsyncIterator[bytes]:
        self.pending = b""
        self.discarding = False
        if self.device.user:
            reader, writer = await serial_asyncio.open_serial_connection(url=self.device.user, baudrate=115200)
            self.writer = writer
            try:
                self.event(f"Connected · {self.device.user}")
                while data := await reader.read(4096):
                    yield data
                raise OSError("user port closed")
            finally:
                self.writer = None
                writer.close()
                await writer.wait_closed()
        else:
            async with self.device.connect() as connection, field_control(connection) as field:
                self.event(f"Connected · {self.device.system} · controller")
                self.field = field
                try:
                    while not self.closing:
                        if poll_field:
                            await poll_field(field)
                        data = await connection.exchange_user_data()
                        if data:
                            yield data
                        else:
                            await asyncio.sleep(0.02)
                finally:
                    self.field = None

    async def send_line(self, line: str) -> bytes:
        if self.device.wireless:
            raise ValueError("Serial input requires a USB connection to the Brain")
        if self.writer is None:
            raise OSError("user port disconnected")
        data = (line + "\n").encode()
        self.writer.write(data)
        await self.writer.drain()
        return data

    def decode(self, data: bytes, raw: bool) -> list[tuple[bytes, bytes]]:
        messages = []
        if not raw or self.session or (self.recording and not self.record_raw):
            frames = (self.pending + data).split(b"\0")
            self.pending = frames.pop()
            for frame in frames:
                if not self.discarding:
                    packet = decode_frame(frame)
                    if len(packet) >= 4:
                        messages.append((packet[:4], packet[4:]))
                self.discarding = False
            if self.discarding or len(self.pending) > 65536:
                self.pending = b""
                self.discarding = True
        else:
            self.pending = b""
        if self.session:
            for stream, payload in messages:
                prefix = "" if stream == b"sout" else f"[{stream.decode(errors='replace')}] "
                self.log(prefix + payload.decode(errors="replace"))
        if self.recording:
            self.recording.write(data if self.record_raw else b"".join(payload for _, payload in messages))
            self.recording.flush()
        return [(b"raw", data)] if raw else messages
