import asyncio
from unittest.mock import AsyncMock

import pytest

from pixi_v5.field import FieldControlError, field_control
from pixi_v5.protocol import (
    CompetitionFlags, CompetitionMode, ControllerCommand, Nack,
    SystemStatus,
)
from pixi_v5.transport import Transport, crc16
from pixi_v5.v5 import Connection


async def test_controller_mode_and_release_packets():
    reader = asyncio.StreamReader()
    writer = AsyncMock()
    requests = []
    replies = iter(["aa555805c1760abcfc", "aa555804c1764643"])

    def write(data):
        requests.append(data)
        reader.feed_data(bytes.fromhex(next(replies)))

    writer.write = write
    connection = Connection(Transport(reader, writer))
    await connection.set_competition_mode(CompetitionMode.AUTONOMOUS)
    await connection.release_competition_control()
    assert [packet[:-2].hex() for packet in requests] == ["c936b84758c1050a00000000", "c936b84758c1050000000000"]
    assert all(crc16(packet) == 0 for packet in requests)


@pytest.fixture
def controller():
    connection = AsyncMock(spec=Connection)
    connection.system_status.return_value = SystemStatus(competition=CompetitionFlags(0))
    return connection


async def test_observation_and_rejected_requests_do_not_take_control(controller):
    async with field_control(controller) as field:
        assert not field.active
        assert not controller.mock_calls
        controller.system_status.return_value = SystemStatus()
        with pytest.raises(FieldControlError, match="field status is unknown"):
            await field.set_mode(CompetitionMode.DRIVER)
        controller.system_status.return_value = SystemStatus(competition=CompetitionFlags.CONNECTED)
        with pytest.raises(FieldControlError, match="already connected"):
            await field.set_mode(CompetitionMode.DRIVER)
        controller.system_status.return_value = SystemStatus(competition=CompetitionFlags(0))
        controller.set_competition_mode.side_effect = Nack(ControllerCommand.COMPETITION_CONTROL, 0x78)
        with pytest.raises(FieldControlError, match="rejected"):
            await field.set_mode(CompetitionMode.DRIVER)
    controller.stop_program.assert_not_awaited()
    controller.release_competition_control.assert_not_awaited()


async def test_field_takeover_clears_ownership(controller):
    async with field_control(controller) as field:
        await field.set_mode(CompetitionMode.DISABLED)
        controller.set_competition_mode.side_effect = Nack(ControllerCommand.COMPETITION_CONTROL, 0x78)
        with pytest.raises(FieldControlError, match="rejected"):
            await field.set_mode(CompetitionMode.DRIVER)
        assert not field.active
    controller.release_competition_control.assert_not_awaited()


async def test_explicit_release_can_recover_an_override_from_another_session(controller):
    async with field_control(controller) as field:
        await field.release()
    controller.release_competition_control.assert_awaited_once()


async def test_context_only_releases(controller):
    async with field_control(controller) as field:
        await field.set_mode(CompetitionMode.AUTONOMOUS)
    controller.stop_program.assert_not_awaited()
    controller.release_competition_control.assert_awaited_once()
