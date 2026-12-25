"""Pass bytes unchanged between a V5 program and this process's stdin and stdout."""

import argparse
import asyncio
import os
import sys
import threading
from contextlib import suppress

import serial_asyncio

from pixi_v5 import ports
from pixi_v5.v5 import MAX_USER_DATA


def add_parser(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser("terminal", help="connect stdin and stdout to a running program")
    parser.add_argument("--device", help="select a V5 Brain or Controller by serial port")
    parser.set_defaults(run=run)


async def run(args: argparse.Namespace) -> int:
    device = ports.find_device(args.device)
    try:
        if device.user:
            await run_usb(device.user)
        else:
            await run_controller(device)
    except* BrokenPipeError:
        # The reader has finished. Keep Python from flushing to it again at exit.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return 0


async def run_usb(port: str) -> None:
    reader, writer = await serial_asyncio.open_serial_connection(url=port, baudrate=115200)

    async def send_input() -> None:
        while data := await read_input(4096):
            writer.write(data)
            await writer.drain()

    try:
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(send_input())
            while data := await reader.read(4096):
                write_output(data)
            raise OSError("user port closed")
    finally:
        writer.transport.abort()
        await writer.wait_closed()


async def run_controller(device: ports.Device) -> None:
    async with device.connect() as connection:
        pending = asyncio.create_task(read_input(MAX_USER_DATA))
        while True:
            # At the end of input, pending stays done with an empty result.
            data = pending.result() if pending.done() else b""
            if data:
                pending = asyncio.create_task(read_input(MAX_USER_DATA))
            output = await connection.exchange_user_data(data)
            write_output(output)
            if not data and not output:
                await asyncio.sleep(0.02)


async def read_input(size: int) -> bytes:
    """Read stdin in a daemon thread, so a blocked read doesn't delay exit."""
    loop = asyncio.get_running_loop()
    result = loop.create_future()

    def finish(data: bytes, error: OSError | None) -> None:
        if result.cancelled():
            return
        if error:
            result.set_exception(error)
        else:
            result.set_result(data)

    def read() -> None:
        data, error = b"", None
        try:
            data = sys.stdin.buffer.raw.read(size)
        except OSError as caught:
            error = caught
        with suppress(RuntimeError):  # The event loop has closed.
            loop.call_soon_threadsafe(finish, data, error)

    threading.Thread(target=read, daemon=True).start()
    return await result


def write_output(data: bytes) -> None:
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()
