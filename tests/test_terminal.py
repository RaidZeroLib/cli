import argparse
import asyncio
import os
import sys
from contextlib import asynccontextmanager

import pytest

from fake_v5 import FakeV5
from pixi_v5 import terminal
from pixi_v5.ports import Device
from pixi_v5.protocol import CommunicationError, Product

DATA = bytes(range(256))


@pytest.fixture
def stdin(monkeypatch):
    """Return the write end of a pipe connected to stdin."""
    read, write = os.pipe()
    with open(read) as reader, open(write, "wb", buffering=0) as writer:
        monkeypatch.setattr(sys, "stdin", reader)
        yield writer


async def read_until(capture, expected):
    output = b""
    async with asyncio.timeout(3):
        while len(output) < len(expected):
            await asyncio.sleep(0.01)
            output += capture.readouterr().out
    assert output == expected


@asynccontextmanager
async def running(monkeypatch, device):
    monkeypatch.setattr(terminal.ports, "find_device", lambda port: device)
    task = asyncio.create_task(terminal.run(argparse.Namespace(device=None)))
    try:
        yield task
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.skipif(sys.platform != "linux", reason="uses a Linux pseudo-terminal")
async def test_usb_passes_bytes_unchanged_and_continues_after_input_ends(monkeypatch, stdin, capsysbinary):
    master, slave = os.openpty()
    try:
        async with running(monkeypatch, Device("unused", os.ttyname(slave))) as task:
            stdin.write(DATA)
            stdin.close()
            received = b""
            async with asyncio.timeout(3):
                while len(received) < len(DATA):
                    received += await asyncio.to_thread(os.read, master, 4096)
            assert received == DATA
            os.write(master, DATA)
            await read_until(capsysbinary, DATA)
            assert not task.done()
    finally:
        os.close(slave)
        os.close(master)


async def test_controller_passes_bytes_unchanged_and_continues_after_input_ends(monkeypatch, stdin, capsysbinary):
    fake = FakeV5(Product.CONTROLLER)

    @asynccontextmanager
    async def connect(device):
        yield await fake.connect()

    monkeypatch.setattr(Device, "connect", connect)
    fake.output = b"start"
    async with running(monkeypatch, Device("controller", None)) as task:
        stdin.write(DATA)
        stdin.close()
        await read_until(capsysbinary, b"start")
        async with asyncio.timeout(3):
            while sum(map(len, fake.inputs)) < len(DATA):
                await asyncio.sleep(0.01)
        assert fake.inputs == [DATA[:224], DATA[224:]]
        fake.output = DATA[:200]
        await read_until(capsysbinary, DATA[:200])
        assert not task.done()


async def test_controller_input_is_not_resent():
    fake = FakeV5(Product.CONTROLLER)
    connection = await fake.connect()
    fake.corrupt_replies = 1
    with pytest.raises(CommunicationError):
        await connection.exchange_user_data(b"go")
    assert fake.inputs == [b"go"]
    fake.corrupt_replies = 1
    fake.output = b"ok"
    await connection.exchange_user_data()
