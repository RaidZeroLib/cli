import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import pytest
from textual.widgets import DataTable, Digits

from pixi_v5.field import FieldControlError, field_control
from pixi_v5.ports import Device
from pixi_v5.protocol import (
    CompetitionFlags, CompetitionMode, ControllerCommand, Nack,
    ProgramSlot, SystemInfo, SystemStatus,
)
from pixi_v5.dashboard import Terminal
from pixi_v5.dashboard_ui import Confirm, FieldError, TerminalApp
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


def info(slot):
    return SystemInfo.decode(bytes(6) + bytes([slot]))


@pytest.fixture
def controller():
    connection = AsyncMock(spec=Connection)
    connection.system_status.return_value = SystemStatus(competition=CompetitionFlags(0))
    connection.system_info.return_value = info(6)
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


@pytest.fixture
def app(controller, monkeypatch):
    @asynccontextmanager
    async def connect(device):
        yield controller

    controller.exchange_user_data.return_value = b""
    controller.stop_program.side_effect = lambda: setattr(controller.system_info, "return_value", info(0))
    monkeypatch.setattr(Device, "connect", connect)
    return TerminalApp(Terminal(Device("test", None)))


@pytest.mark.parametrize("key", ["q", "ctrl+q"])
async def test_quit_releases_without_confirmation(app, controller, key):
    async with app.run_test() as pilot:
        await pilot.press("a", key)
        controller.release_competition_control.assert_awaited_once()
    controller.stop_program.assert_not_awaited()


async def test_release_keeps_program_and_terminal_running(app, controller):
    async with app.run_test() as pilot:
        await pilot.press("d")
        await app.screen.action_command("fc release")
        assert isinstance(app.screen, Confirm)
        controller.release_competition_control.assert_not_awaited()
        await pilot.press("y")
        assert app.screen.mode == "none"
        await pilot.press("q")
    controller.stop_program.assert_not_awaited()
    controller.release_competition_control.assert_awaited_once()


async def test_terminal_detects_physical_stop(app, controller):
    async with app.run_test() as pilot:
        await pilot.press("s")
        controller.system_info.return_value = info(0)
        async with asyncio.timeout(2):
            while app.screen.mode != "none":
                await asyncio.sleep(0.05)
        controller.release_competition_control.assert_awaited_once()
        await pilot.press("q")
    controller.stop_program.assert_not_awaited()


async def test_while_controlling_only_explicit_stop_stops_program(app, controller):
    async with app.run_test() as pilot:
        await pilot.press("d")
        for command in ("upload", "reconnect"):
            await app.screen.action_command(command)
        controller.stop_program.assert_not_awaited()
        controller.release_competition_control.assert_not_awaited()
        await pilot.press("x")
        async with asyncio.timeout(2):
            while app.screen.mode != "none":
                await asyncio.sleep(0.05)
        controller.stop_program.assert_awaited_once()
        controller.release_competition_control.assert_awaited_once()
        await pilot.press("q")


@pytest.mark.parametrize("error", [
    ConnectionError("lost acknowledgment"), Nack(ControllerCommand.COMPETITION_CONTROL, 0xFF),
])
async def test_unexpected_failure_disconnects_without_enabling_driver_control(app, controller, error):
    controller.set_competition_mode.side_effect = error
    async with app.run_test() as pilot:
        await pilot.press("a")
        async with asyncio.timeout(2):
            while app.screen.status != "Disconnected":
                await asyncio.sleep(0.05)
        controller.stop_program.assert_not_awaited()
        controller.release_competition_control.assert_not_awaited()


@pytest.mark.parametrize("action", ["a", "release"])
async def test_field_rejection_keeps_terminal_connected(app, controller, action):
    rejection = Nack(ControllerCommand.COMPETITION_CONTROL, 0x78)
    async with app.run_test() as pilot:
        if action == "a":
            controller.set_competition_mode.side_effect = rejection
            await pilot.press("a")
            controller.set_competition_mode.assert_awaited_once()
        else:
            controller.release_competition_control.side_effect = rejection
            await app.screen.action_command("fc release")
            await pilot.press("y")
            controller.release_competition_control.assert_awaited_once()
        assert isinstance(app.screen, FieldError)
        await pilot.press("escape")
        await pilot.pause()
        assert controller.set_competition_mode.await_count == (1 if action == "a" else 0)
        assert app.screen.status == "Listening"
        assert not app.screen.controlling
        await pilot.press("q")


async def test_timer_and_run_history(app):
    async with app.run_test() as pilot:
        await pilot.press("a")
        assert app.screen.mode == "autonomous"
        assert app.screen.query_one(Digits).value != "-:--.-"
        await pilot.press("d", "s")
        assert app.screen.mode == "disabled"
        table = app.screen.query_one(DataTable)
        assert [table.get_row_at(i)[1].plain for i in range(table.row_count)] == ["autonomous", "driver"]

async def test_controller_lists_installed_programs(app, controller):
    controller.system_info.return_value = info(1)
    controller.slots.return_value = [ProgramSlot(1, "Bot", None), ProgramSlot(7, "Skills", None)]
    async with app.run_test() as pilot:
        assert not app.screen.query("#input-hint")
        await pilot.press("enter")
        assert app.screen is app.console_screen
        await pilot.press("r")
        async with asyncio.timeout(2):
            while not app.screen.choices:
                await asyncio.sleep(0.02)
        assert app.screen.choices == controller.slots.return_value
        running = app.screen.options.get_option_at_index(0).prompt
        longest = app.screen.options.get_option_at_index(1).prompt
        assert running.plain.index("● Running") == longest.cell_len + 3
        await pilot.press("down", "enter")
        controller.run_program.assert_awaited_once_with(7)
        controller.slots.return_value = []
        await pilot.press("r")
        await pilot.pause()
        assert app.screen.options.get_option_at_index(0).prompt.plain == "No programs installed"

@pytest.mark.parametrize("key", ["d", "a", "s"])
async def test_run_keeps_field_control_disabled(app, controller, key):
    controller.slots.return_value = [ProgramSlot(1, "Practice", None)]

    async def start(slot):
        assert app.console_screen.mode == "disabled"
        controller.system_info.return_value = info(0)

    controller.run_program.side_effect = start
    async with app.run_test() as pilot:
        await pilot.press(key, "r", "enter")
        await pilot.pause(0.6)
        controller.run_program.assert_awaited_once_with(1)
        controller.set_competition_mode.assert_awaited_with(CompetitionMode.DISABLED)
        controller.stop_program.assert_not_awaited()
        controller.release_competition_control.assert_not_awaited()
        controller.system_info.return_value = info(1)
        await pilot.press("d")
        assert app.screen.mode == "driver"


async def test_run_aborts_if_disable_is_rejected(app, controller):
    controller.slots.return_value = [ProgramSlot(1, "Practice", None)]
    async with app.run_test() as pilot:
        await pilot.press("d")
        controller.set_competition_mode.side_effect = Nack(ControllerCommand.COMPETITION_CONTROL, 0x78)
        await pilot.press("r", "enter")
        assert isinstance(app.screen, FieldError)
        controller.run_program.assert_not_awaited()
