import asyncio
import gzip
import random
from contextlib import nullcontext
from unittest.mock import AsyncMock

import pytest

from fake_v5 import FakeV5
from pixi_v5 import v5
from pixi_v5.transport import Transport

# Expected values computed with pros-cli 3.5.6's implementation of the same protocol


def test_crc32():
    assert v5.crc32(b"123456789") == 0x89A1897F
    assert v5.crc32(bytes(range(256)) * 4) == 0x91566C1B


async def test_upload_to_brain():
    brain = FakeV5()
    binary = bytes(range(256)) * 40 + b"end"
    await v5.upload_program(brain.connect(), binary, slot=3, name="robot",
                            ide="PROS", icon="USER011x.bmp", description="test")

    assert brain.events == [("stop",), ("file", "slot_3.ini"), ("file", "slot_3.bin")]
    kind, data, after = brain.files["slot_3.bin"]
    assert (kind, gzip.decompress(data), after) == ("bin", binary, v5.AfterUpload.SCREEN)
    kind, ini, _ = brain.files["slot_3.ini"]
    assert kind == "ini"
    assert "ide=PROS\n" in ini.decode()
    assert "name=robot\nslot=2\n" in ini.decode()


@pytest.mark.parametrize("window, chunk", [(512, 512), (515, 512), (8192, 4096)])
async def test_write_uses_aligned_window_up_to_4096(window, chunk):
    brain = FakeV5()
    brain.window = window
    await brain.connect().write_file("robot.bin", bytes(chunk + 1), "bin")
    assert brain.writes == [chunk, 4]


async def test_upload_over_controller_uses_download_channel(monkeypatch):
    controller = FakeV5(product=v5.Product.CONTROLLER)
    polls = []

    async def wait(seconds):
        polls.append(seconds)
        controller.corrupt_replies = int(len(polls) == 1)
        controller.channel = 5 if len(polls) >= 3 else 9

    monkeypatch.setattr(v5.asyncio, "sleep", wait)
    data = random.Random(8).randbytes(1024)
    connection = controller.connect()
    async with connection.download_channel():
        await v5.upload_program(connection, data, slot=1, name="robot",
                                ide="PROS", icon="USER011x.bmp", after=v5.AfterUpload.RUN)

    assert len(polls) == 3
    assert controller.writes[1:4] == [168] * 3
    assert controller.events[0] == ("radio", "download")
    assert controller.events[-1] == ("radio", "pit")
    assert controller.files["slot_1.bin"][2] == v5.AfterUpload.RUN


async def test_reads_output_over_controller():
    controller = FakeV5(product=v5.Product.CONTROLLER)
    controller.output = b"\x09soutready\0"
    assert await controller.connect().read_user_output() == b"\x09soutready\0"


async def test_reconnect_failure_restores_radio_and_timeout(monkeypatch):
    controller = FakeV5(product=v5.Product.CONTROLLER)
    link = Transport(*controller.streams(), timeout=0.3)
    connection = v5.Connection(link)
    monkeypatch.setattr(v5, "RADIO_SWITCH_TIMEOUT", 0)
    with pytest.raises(v5.V5Error, match="did not reconnect"):
        async with connection.download_channel():
            pytest.fail("controller did not reconnect")
    assert controller.events == [("radio", "download"), ("radio", "pit")]
    assert link.timeout == 0.3


async def test_zero_window_stops_before_writing():
    brain = FakeV5()
    brain.window = 0
    with pytest.raises(v5.V5Error, match="transfer window"):
        await brain.connect().write_file("robot.bin", b"program", "bin")
    assert not brain.writes


async def test_small_window_on_existing_download_channel():
    controller = FakeV5(product=v5.Product.CONTROLLER)
    controller.window = 256
    controller.channel = 5
    connection = controller.connect()
    async with connection.download_channel():
        await connection.write_file("test.bin", bytes(1025), "bin")
    assert controller.writes == [256] * 4 + [4]
    assert controller.events == [("file", "test.bin")]


@pytest.mark.parametrize("fallback_fails", [False, True])
async def test_wireless_retry_restarts_file_sequentially(monkeypatch, fallback_fails):
    controller = FakeV5(product=v5.Product.CONTROLLER)
    original = controller._handle

    def handle(command, payload):
        if command == v5.Command.FILE_INIT and controller.writes and fallback_fails:
            controller.nack = v5.Command.FILE_WRITE
        if command == v5.Command.FILE_WRITE and not controller.writes:
            controller.corrupt_replies = 1
        return original(command, payload)

    monkeypatch.setattr(controller, "_handle", handle)
    monkeypatch.setattr(v5.asyncio, "sleep", AsyncMock())
    data = bytes(range(256)) * 4
    connection = controller.connect()
    expected = pytest.raises(v5.V5Error, match="FILE_WRITE failed") if fallback_fails else nullcontext()
    with expected:
        async with connection.download_channel():
            await connection.write_file("test.bin", data, "bin", v5.AfterUpload.RUN)
    if fallback_fails:
        assert controller.writes == [168] * 3
        assert not controller.files
    else:
        assert controller.writes == [168, 168, 168, 512, 512]
        assert controller.files["test.bin"] == ("bin", data, v5.AfterUpload.RUN)


@pytest.mark.parametrize("upload_failed", [False, True])
async def test_restore_error_warns_without_changing_upload_result(monkeypatch, caplog, upload_failed):
    controller = FakeV5(product=v5.Product.CONTROLLER)
    link = Transport(*controller.streams(), timeout=0.3)
    connection = v5.Connection(link)
    monkeypatch.setattr(v5.asyncio, "sleep", AsyncMock())

    expected = pytest.raises(v5.V5Error, match="write failed") if upload_failed else nullcontext()
    with expected:
        async with connection.download_channel():
            controller.nack = v5.Command.RADIO
            if upload_failed:
                raise v5.V5Error("write failed")

    assert "Could not restore the pit channel" in caplog.text
    assert link.timeout == 0.3
    await connection.write_file("test.bin", bytes(1024), "bin")
    assert controller.writes == [512, 512]


async def test_nested_download_keeps_outer_pipeline_active(monkeypatch):
    controller = FakeV5(product=v5.Product.CONTROLLER)
    connection = controller.connect()
    monkeypatch.setattr(v5.asyncio, "sleep", AsyncMock())
    async with connection.download_channel():
        async with connection.download_channel():
            assert controller.channel == 5
        await connection.write_file("test.bin", bytes(672), "bin")
    assert controller.writes == [168] * 4
    assert controller.events == [("radio", "download"), ("file", "test.bin"), ("radio", "pit")]


async def test_cancellation_restores_pit_channel():
    controller = FakeV5(product=v5.Product.CONTROLLER)
    connection = controller.connect()
    with pytest.raises(asyncio.CancelledError):
        async with connection.download_channel():
            raise asyncio.CancelledError
    assert controller.events == [("radio", "download"), ("radio", "pit")]
