import asyncio
import random
from contextlib import nullcontext
from unittest.mock import AsyncMock, call

import pytest

from fake_v5 import FakeV5
from pixi_v5 import v5
from pixi_v5.protocol import (
    AfterUpload, Command, CompetitionFlags, FileInitReply, Icon, Nack, Product, ProductFlags, ProductInfo, ProgramSlot,
    SystemFlags, SystemInfo, SystemStatus, V5Error,
)
from pixi_v5.transfer import File, Transfer
from pixi_v5.transport import Transport

# Expected values computed with pros-cli 3.5.6's implementation of the same protocol


def test_crc32():
    assert v5.crc32(b"123456789") == 0x89A1897F
    assert v5.crc32(bytes(range(256)) * 4) == 0x91566C1B


async def test_unknown_product_flags_do_not_imply_a_connection():
    link = AsyncMock(spec=Transport)
    link.simple.return_value = bytes.fromhex("01 00 00 00 4c 11 80 00")
    info = await v5.Connection(link).product()
    assert info.flags == 0x80
    assert not info.connected


async def test_system_info():
    link = AsyncMock(spec=Transport)
    link.extended.return_value = bytes.fromhex("00 08 00 00 9d 3b 91")
    assert await v5.Connection(link).system_info() == SystemInfo(
        flags=SystemFlags.DOWNLOAD, brain_battery=100, controller_battery=72,
        partner_battery=24, radio_quality=88, current_program=0x91,
    )
    link.extended.assert_awaited_once_with(Command.SYSTEM_FLAGS)

    with pytest.raises(V5Error, match="incomplete system info"):
        SystemInfo.decode(bytes(6))


def test_unknown_icon_number_raises():
    with pytest.raises(ValueError):
        Icon.from_number(0xFFFF)


async def test_slots_skip_empty_entries_across_pages():
    link = AsyncMock(spec=Transport)
    link.extended.side_effect = [
        b"\x89\x86\x03\x05Main\0\x9a\x03\x04Bot\0",
        b"\x89\xff\xff\x07Skills\0",
    ]
    assert await v5.Connection(link).slots() == [
        ProgramSlot(1, "Main", Icon.PROS),
        ProgramSlot(4, "Bot", Icon.VEXCODE_BLOCKS),
        ProgramSlot(8, "Skills", None),
    ]
    assert link.extended.await_args_list == [call(0x31), call(0x32)]


def test_decode_slots_with_empty_or_missing_names():
    assert ProgramSlot.decode(0, b"") == []
    assert ProgramSlot.decode(1, b"\x8e\x03\x00") == [ProgramSlot(1, "", Icon.ROBOT_MESH)]
    with pytest.raises(V5Error, match="slot 1"):
        ProgramSlot.decode(1, b"\x01\x00\x05Bot")


async def test_system_status_reads_optional_brain_id():
    link = AsyncMock(spec=Transport)
    connection = v5.Connection(link)
    link.extended.return_value = bytes(17)
    assert await connection.system_status() == SystemStatus()
    link.extended.assert_awaited_with(Command.SYSTEM_STATUS)

    link.extended.return_value = bytes(17) + bytes.fromhex("78 56 34 12 00 00 50 01") + bytes(12)
    assert await connection.system_status() == SystemStatus(
        brain_id=0x12345678, competition=CompetitionFlags.CONNECTED | CompetitionFlags.AUTONOMOUS,
    )


async def test_tethered_controller_bypasses_radio():
    controller = FakeV5(product=Product.CONTROLLER, paired=False, nack=Command.SYSTEM_FLAGS)
    controller.tethered = True
    connection = await controller.connect()
    async with connection.download_channel():
        assert not connection.on_download_channel
    assert not controller.events


async def test_upload_over_controller_uses_download_channel(monkeypatch):
    controller = FakeV5(product=Product.CONTROLLER)
    polls = []

    async def wait(seconds):
        polls.append(seconds)
        controller.corrupt_replies = int(len(polls) == 1)
        controller.flags = 0x14E00 if len(polls) >= 3 else 0x14600

    monkeypatch.setattr(v5.asyncio, "sleep", wait)
    data = random.Random(8).randbytes(1024)
    connection = await controller.connect()
    async with connection.download_channel():
        await Transfer(connection).write(File("test.bin", data), AfterUpload.RUN)

    assert len(polls) == 3
    assert controller.writes[:3] == [168] * 3
    assert controller.events[0] == ("radio", "download")
    assert controller.events[-1] == ("radio", "pit")
    assert controller.files["test.bin"][2] == AfterUpload.RUN


async def test_reconnect_failure_restores_pit_and_keeps_transport_timeout(monkeypatch):
    controller = FakeV5(product=Product.CONTROLLER)
    link = Transport(*controller.streams(), timeout=0.3)
    connection = v5.Connection(link)
    await connection.initialize_radio()
    monkeypatch.setattr(v5, "RADIO_SWITCH_TIMEOUT", 0)
    with pytest.raises(V5Error, match="did not reconnect"):
        async with connection.download_channel():
            pytest.fail("controller did not reconnect")
    assert controller.events == [("radio", "download"), ("radio", "pit")]
    assert link.timeout == 0.3


@pytest.mark.parametrize("upload_failed", [False, True])
async def test_restore_error_warns_without_changing_upload_result(monkeypatch, caplog, upload_failed):
    controller = FakeV5(product=Product.CONTROLLER)
    link = Transport(*controller.streams(), timeout=0.3)
    connection = v5.Connection(link)
    await connection.initialize_radio()
    monkeypatch.setattr(v5.asyncio, "sleep", AsyncMock())

    expected = pytest.raises(V5Error, match="write failed") if upload_failed else nullcontext()
    with expected:
        async with connection.download_channel():
            controller.nack = Command.FILE_CONTROL
            if upload_failed:
                raise V5Error("write failed")

    assert "Could not restore the pit channel" in caplog.text
    assert link.timeout == 0.3
    await Transfer(connection).write(File("test.bin", bytes(1024)))
    assert controller.writes == [512, 512]


async def test_nested_download_keeps_outer_pipeline_active(monkeypatch):
    controller = FakeV5(product=Product.CONTROLLER)
    connection = await controller.connect()
    monkeypatch.setattr(v5.asyncio, "sleep", AsyncMock())
    async with connection.download_channel():
        async with connection.download_channel():
            assert await connection.product() == ProductInfo(Product.CONTROLLER, ProductFlags.RADIO_CONNECTED)
            assert SystemFlags.DOWNLOAD in (await connection.system_info()).flags
        await Transfer(connection).write(File("test.bin", bytes(672)))
    assert controller.writes == [168] * 4
    assert controller.events == [("radio", "download"), ("file", "test.bin"), ("radio", "pit")]


async def test_cancellation_restores_pit_channel():
    controller = FakeV5(product=Product.CONTROLLER)
    connection = await controller.connect()
    with pytest.raises(asyncio.CancelledError):
        async with connection.download_channel():
            raise asyncio.CancelledError
    assert controller.events == [("radio", "download"), ("radio", "pit")]


async def test_radio_rejection_is_not_a_reconnect_timeout(monkeypatch):
    controller = FakeV5(product=Product.CONTROLLER)
    connection = await controller.connect()
    controller.nack = Command.SYSTEM_FLAGS
    monkeypatch.setattr(v5, "RADIO_POLL_INTERVAL", 0)
    with pytest.raises(Nack) as error:
        async with connection.download_channel():
            pytest.fail("rejected radio probe")
    assert error.value.command == Command.SYSTEM_FLAGS
    assert controller.events[-1] == ("radio", "pit")


def test_file_init_reply():
    data = bytes.fromhex("00 02 00 00 30 00 78 56 34 12")
    assert FileInitReply.decode(data) == FileInitReply(window_size=512)
    with pytest.raises(V5Error, match="invalid file transfer reply"):
        FileInitReply.decode(data[:-1])


async def test_only_file_error_means_missing_file():
    brain = FakeV5(nack=Command.FILE_INFO)
    connection = await brain.connect()
    brain.nack_code = 0xD3
    assert await connection.file_metadata("missing.bin") is None
    brain.nack_code = 0xDC
    with pytest.raises(Nack, match="filesystem full"):
        await connection.file_metadata("missing.bin")
