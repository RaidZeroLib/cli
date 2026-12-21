import asyncio
from contextlib import nullcontext
from unittest.mock import AsyncMock

import pytest

from fake_v5 import FakeV5
from pixi_v5 import v5
from pixi_v5.protocol import AfterUpload, Command, Nack, Product, SystemFlags, V5Error
from pixi_v5.transfer import File, Transfer


@pytest.mark.parametrize("window, chunk", [(512, 512), (8192, 4096)])
async def test_write_uses_window_up_to_4096(window, chunk):
    brain = FakeV5()
    brain.window = window
    await Transfer(await brain.connect()).write(File("robot.bin", bytes(chunk + 1)))
    assert brain.writes == [chunk, 4]


async def test_zero_window_stops_before_writing():
    brain = FakeV5()
    brain.window = 0
    with pytest.raises(V5Error, match="transfer window"):
        await Transfer(await brain.connect()).write(File("robot.bin", b"program"))
    assert not brain.writes


@pytest.mark.parametrize("window, writes", [(256, [256] * 4 + [4]), (512, [168] * 6 + [20])])
async def test_existing_download_channel_without_switch(window, writes):
    controller = FakeV5(product=Product.CONTROLLER)
    controller.window = window
    controller.flags |= SystemFlags.DOWNLOAD
    connection = await controller.connect()
    assert connection.on_download_channel
    await Transfer(connection).write(File("test.bin", bytes(1025)))
    assert controller.writes == writes
    assert controller.events == [("file", "test.bin")]


@pytest.mark.parametrize("fallback_fails", [False, True])
async def test_wireless_retry_restarts_file_sequentially(monkeypatch, fallback_fails):
    controller = FakeV5(product=Product.CONTROLLER)
    original = controller._handle

    def handle(command, payload):
        if command == Command.FILE_INIT and controller.writes and fallback_fails:
            controller.nack = Command.FILE_WRITE
        if command == Command.FILE_WRITE and not controller.writes:
            controller.corrupt_replies = 1
        return original(command, payload)

    monkeypatch.setattr(controller, "_handle", handle)
    monkeypatch.setattr(v5.asyncio, "sleep", AsyncMock())
    data = bytes(range(256)) * 4
    connection = await controller.connect()
    expected = pytest.raises(Nack, match="FILE_WRITE failed") if fallback_fails else nullcontext()
    with expected:
        async with connection.download_channel():
            await Transfer(connection).write(File("test.bin", data), AfterUpload.RUN)
    if fallback_fails:
        assert controller.writes == [168] * 3
        assert not controller.files
    else:
        assert controller.writes == [168, 168, 168, 512, 512]
        assert controller.files["test.bin"] == ("bin", data, AfterUpload.RUN)


async def test_cancelled_write_closes_partial_file(monkeypatch):
    brain = FakeV5()
    connection = await brain.connect()
    monkeypatch.setattr(connection, "file_write", AsyncMock(side_effect=asyncio.CancelledError))
    with pytest.raises(asyncio.CancelledError):
        await Transfer(connection).write(File("test.bin", b"test"), AfterUpload.RUN)
    assert brain.transfer is None
    assert not brain.files


async def test_verification_rejects_missing_file(monkeypatch):
    connection = await FakeV5().connect()
    monkeypatch.setattr(connection, "file_metadata", AsyncMock(return_value=None))
    with pytest.raises(V5Error, match="verification failed for test.txt"):
        await Transfer(connection).write(File("test.txt", b"test"))


@pytest.mark.parametrize("code, retry", [(0xCE, True), (0xDC, False), (0xAB, False)])
async def test_pipeline_only_retries_request_crc_nack(monkeypatch, code, retry):
    controller = FakeV5(product=Product.CONTROLLER)
    controller.flags |= SystemFlags.DOWNLOAD
    connection = await controller.connect()
    write = connection.file_write
    attempts = []

    async def reject_pipeline(chunks, *, depth):
        attempts.append(depth)
        if depth > 1:
            raise Nack(Command.FILE_WRITE, code)
        await write(chunks, depth=depth)

    monkeypatch.setattr(connection, "file_write", reject_pipeline)
    monkeypatch.setattr(v5.asyncio, "sleep", AsyncMock())
    expected = nullcontext() if retry else pytest.raises(Nack)
    with expected:
        await Transfer(connection).write(File("test.bin", bytes(1024)))
    assert attempts == ([3, 1] if retry else [3])
    assert ("test.bin" in controller.files) == retry
