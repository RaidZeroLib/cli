import asyncio
import io
import os
import sys
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock

import pytest
from textual.widgets import DataTable, Input

from pixi_v5.ports import Device
from pixi_v5.protocol import ProgramSlot
from pixi_v5.program import Program, UploadSettings
from pixi_v5.dashboard import Terminal
from pixi_v5.dashboard_ui import Commands, Console, SerialInput, TerminalApp, Upload


def test_output_framing_and_recording():
    terminal = Terminal(Device("system", "user"))
    terminal.recording = io.BytesIO()
    assert terminal.decode(b"\x09southel", False) == []
    assert terminal.decode(b"p\0\xff\0\x06serr!\0", False) == [(b"sout", b"help"), (b"serr", b"!")]
    assert terminal.recording.getvalue() == b"help!"
    terminal.record_raw = True
    terminal.decode(b"x" * 70000, False)
    assert not terminal.pending
    assert terminal.decode(b"\x06soutx\0\x06souty\0", False) == [(b"sout", b"y")]
    assert terminal.recording.getvalue().endswith(b"\x06soutx\0\x06souty\0")


@pytest.fixture
def brain(monkeypatch):
    connection = AsyncMock()

    @asynccontextmanager
    async def connect(device):
        yield connection

    async def receive(self, poll_field=None):
        yield b""
        await asyncio.Event().wait()

    monkeypatch.setattr(Device, "connect", connect)
    monkeypatch.setattr(Terminal, "receive", receive)
    return connection


async def test_local_commands_and_serial_draft_are_isolated(brain):
    terminal = Terminal(Device("system", "user"))
    terminal.writer = Mock(drain=AsyncMock())
    app = TerminalApp(terminal)
    async with app.run_test() as pilot:
        await pilot.press("enter", "/", "s", "t", "o", "p", "escape")
        assert isinstance(app.screen, Console)
        await pilot.press("/", "r", "a", "tab")
        assert isinstance(app.screen, Commands)
        assert app.screen.query_one(Input).value == "/raw"
        await pilot.press("enter")
        assert app.raw
        terminal.writer.write.assert_not_called()
        assert await pilot.click("#input-hint", offset=(5, 1))
        assert isinstance(app.screen, SerialInput)
        terminal.writer.write.assert_not_called()
        assert app.screen.query_one(Input).value == ""
        await pilot.press("/", "s", "t", "o", "p", "enter")
        terminal.writer.write.assert_called_once_with(b"/stop\n")
        console = app.console_screen
        assert "›2f 73 74 6f 70 0a" in console.raw_log.lines[-1].text
        assert console.output.events[-1] == console.raw_log.events[-1]
        assert isinstance(app.screen, SerialInput)
        assert app.screen.query_one(Input).value == ""
        await pilot.press("s", "q", "enter")
        terminal.writer.write.assert_called_with(b"sq\n")
        brain.stop_program.assert_not_awaited()
        await pilot.press("up")
        assert app.screen.query_one(Input).value == "sq"
        await pilot.press("escape", "enter")
        assert app.screen.query_one(Input).value == ""
        await pilot.press("up")
        assert app.screen.query_one(Input).value == "sq"
        await pilot.press("escape")
        assert isinstance(app.screen, Console)
        await pilot.press("x")
        brain.stop_program.assert_awaited_once()


async def test_build_failure_and_cancel_never_start_a_program(tmp_path, monkeypatch, brain):
    terminal = Terminal(Device("system", "user"))
    brain.slots.return_value = [ProgramSlot(2, "Practice", None)]
    program = Program(tmp_path, "pros", "broken", UploadSettings("broken"))
    monkeypatch.setattr(Program, "load_all", lambda: {"broken": program})
    monkeypatch.setattr(Program, "load", lambda key: program)
    process = Mock(stdout=asyncio.StreamReader(), returncode=1, wait=AsyncMock(return_value=1))
    process.stdout.feed_data(b"src/main.cpp: error\n")
    process.stdout.feed_eof()
    retry = Mock(stdout=asyncio.StreamReader(), returncode=None, communicate=AsyncMock())
    monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(side_effect=[process, retry]))
    terminal.session = (tmp_path / "session.log").open("w+", encoding="utf-8")
    app = TerminalApp(terminal)
    async with app.run_test() as pilot:
        await pilot.press("/", "u", "enter")
        assert app.screen.choices == ["broken"]
        await pilot.press("escape")
        await pilot.press("u", "enter", "y")
        assert isinstance(app.screen, Upload)
        await app.screen.worker.wait()
        assert isinstance(app.screen, Upload)
        await pilot.press("u", "escape")
        assert isinstance(app.screen, Console)
        await pilot.press("/", "r", "u", "tab")
        assert app.screen.query_one(Input).value == "/run"
        await pilot.press("enter")
        assert app.screen.choices == brain.slots.return_value
        assert "Practice" in app.screen.options.get_option_at_index(0).prompt.plain
        await pilot.press("escape")
        brain.run_program.assert_not_awaited()
        retry.send_signal.assert_called_once()
        await pilot.press("r", "2")
        brain.run_program.assert_awaited_once_with(2)
    terminal.session.seek(0)
    log = terminal.session.read()
    terminal.session.close()
    assert "Build or upload failed · broken" in log and "Upload cancelled" in log
    assert "src/main.cpp" not in log and "Started slot 2" in log


@pytest.mark.skipif(sys.platform != "linux", reason="uses a Linux pseudo-terminal")
async def test_usb_input_and_output():
    master, slave = os.openpty()
    terminal = Terminal(Device("unused", os.ttyname(slave)))
    stream = terminal.receive()
    try:
        async with asyncio.timeout(3):
            async with asyncio.TaskGroup() as tasks:
                read = tasks.create_task(anext(stream))
                while not terminal.writer:
                    await asyncio.sleep(0.01)
                os.write(master, b"\x06sout!\0")
                await terminal.send_line("/run 2")
            assert read.result() == b"\x06sout!\0"
            os.set_blocking(master, False)
            assert os.read(master, 100) == b"/run 2\n"
    finally:
        await stream.aclose()
        os.close(slave)
        os.close(master)


@pytest.mark.parametrize("raw", [False, True])
async def test_redirected_output_and_session_log(tmp_path, monkeypatch, capsysbinary, raw):
    import argparse
    from pixi_v5 import dashboard

    data = b"\x06soutA\0\x06serrB\0"

    async def receive(self):
        self.event("Connected")
        yield data

    monkeypatch.setattr(Terminal, "receive", receive)
    output, log = tmp_path / "robot.bin", tmp_path / "session.log"
    monkeypatch.setattr(dashboard.ports, "find_device", lambda port: Device("system", "user"))
    args = argparse.Namespace(device=None, raw=raw, headless=False, output=output, log=log)
    assert await dashboard.run(args) == 0
    out, err = capsysbinary.readouterr()
    assert out == (data if raw else b"A")
    assert err == (b"" if raw else b"B")
    assert output.read_bytes() == (data if raw else b"AB")
    session = log.read_text()
    assert "Connected" in session and " A\n" in session and "[serr] B" in session
    assert "Session ended" in session
    args.log = output
    with pytest.raises(ValueError, match="different files"):
        await dashboard.run(args)


@pytest.mark.parametrize("key", ["space", "end", "click"])
async def test_output_follows_only_at_bottom(brain, key):
    app = TerminalApp(Terminal(Device("system", "user")))
    async with app.run_test() as pilot:
        console = app.screen
        log = console.output
        for i in range(50):
            console.write(str(i))
        await pilot.pause()
        assert log.max_scroll_y > 0 and log.is_vertical_scroll_end

        assert not console.latest.display
        region = log.region
        await pilot.press("up")
        await pilot.pause(0.3)
        assert console.latest.display
        assert log.region == region
        position = log.scroll_y
        assert not log.is_vertical_scroll_end
        console.write("still reading")
        await pilot.pause()
        assert log.scroll_y == position

        if key == "click":
            assert await pilot.click("#latest")
        else:
            await pilot.press(key)
        await pilot.pause(0.3)
        assert not console.latest.display
        for i in range(80):
            console.write(str(i))
            if i % 20 == 0:
                await pilot.pause()
        await pilot.pause()
        assert log.is_vertical_scroll_end


async def test_copy_output_without_wrapping(brain):
    app = TerminalApp(Terminal(Device("system", "user")))
    async with app.run_test(size=(65, 24)) as pilot:
        console = app.screen
        assert not console.query("#top")
        assert not console.query(DataTable)
        assert console.query("#input-hint")
        message = "0123456789" * 10
        console.write(message)
        await pilot.pause()
        log = console.output
        assert log.scrollbar_size_horizontal == 0
        assert log.max_scroll_x > 0
        assert len(log.lines) == 1
        assert log.lines[0].text.endswith(message)
        start = log.lines[0].text.index(message) + 1
        await pilot.mouse_down(log, offset=(start, 1))
        await pilot.hover(log, offset=(start + 7, 1))
        highlighted = "".join(segment.text for segment in log.render_line(0) if segment.style.reverse)
        assert highlighted == message[:8]
        await pilot.mouse_up(log, offset=(start + 7, 1))
        await pilot.press("ctrl+c")
        assert app.clipboard == message[:8]


async def test_raw_rows_fit_panel_and_preserve_bytes_on_resize(brain):
    app = TerminalApp(Terminal(Device("system", "user")), raw=True)
    async with app.run_test(size=(84, 30)) as pilot:
        console = app.screen
        log = console.raw_log
        data = b"V5\x00\xff ~" + bytes(range(31))
        for width, count in [(168, 16), (104, 8)]:
            await pilot.resize_terminal(width, 30)
            start = len(log.lines)
            console.write_raw(data)
            await pilot.pause()
            rows = [line.text for line in log.lines[start:]]
            assert all(len(row) <= log.scrollable_content_region.width for row in rows)
            assert len({row.index("│") for row in rows}) == 1
            assert rows[0].split("│")[1].startswith("V5.. ~")
            assert all(len(row.split("│")[1]) == count for row in rows)
            indent = len(app.terminal.timestamp()) + 1
            assert b"".join(bytes.fromhex(row[indent:].split("│")[0]) for row in rows) == data


async def test_select_while_scrolling(brain):
    app = TerminalApp(Terminal(Device("system", "user")))
    async with app.run_test() as pilot:
        console = app.screen
        log = console.output
        for i in range(100):
            console.write(f"output {i}")
        await pilot.pause()
        pos = log.scroll_y
        assert pos > 0
        await pilot.mouse_down(log, offset=(10, 3))
        await pilot.hover(log, offset=(15, 3))
        console.write("more")
        await pilot.pause()
        await pilot.mouse_up(log, offset=(15, 3))
        await pilot.press("ctrl+c")
        assert app.clipboard == "output"
        assert log.scroll_y == pos
        await pilot.press("space")
        console.write("following")
        await pilot.pause()
        assert log.is_vertical_scroll_end


async def test_raw_panel_keeps_decoded_output_in_place(monkeypatch):
    chunks = asyncio.Queue()

    async def receive(self, poll_field=None):
        while True:
            yield await chunks.get()

    monkeypatch.setattr(Terminal, "receive", receive)
    terminal = Terminal(Device("system", "user"))
    terminal.recording = io.BytesIO()
    terminal.recording.name = "robot.txt"
    app = TerminalApp(terminal)
    async with app.run_test(size=(100, 30)) as pilot:
        console = app.screen
        for i in range(50):
            console.write("x" * 70)
        await pilot.pause()
        position = console.output.scroll_y
        await chunks.put(b"\x06sout")
        await pilot.pause()
        await console.action_command("raw")
        await pilot.pause()
        assert "06 73 6f 75 74" in console.raw_log.lines[0].text
        assert console.output.scroll_y == position
        await chunks.put(b"A\0")
        await pilot.pause()
        assert console.output.lines[-1].text.endswith(" A")
        assert "41 00" in console.raw_log.lines[-1].text
        assert terminal.recording.getvalue() == b"A"
        await pilot.press("tab")
        assert console.raw_log.has_focus
        await console.action_command("raw")
        assert not console.raw_log.display
        console.write_sent("B", b"B\n")
        await chunks.put(b"\x06soutC\0")
        await pilot.pause()
        await console.action_command("raw")
        await pilot.pause()
        assert len(console.raw_log.lines) == 4
        assert "›42 0a" in console.raw_log.lines[-2].text
        assert list(console.raw_log.events)[-3:] == list(console.output.events)[-3:]
        assert terminal.recording.getvalue() == b"AC"
        await console.action_command("raw")
        console.write_sent("D", b"D\n")
        console.action_clear()
        await console.action_command("raw")
        await pilot.pause()
        assert not console.raw_log.lines


async def test_scroll_matches_reads_in_both_directions(brain):
    app = TerminalApp(Terminal(Device("system", "user")))
    async with app.run_test(size=(100, 24)) as pilot:
        console = app.screen
        output, raw = console.output, console.raw_log
        for i in range(80):
            console.event_number += 1
            console.write(str(i))
            console.write_raw(bytes(24))
        await pilot.pause()

        def last_read(log):
            return log.events[log.scroll_offset.y + log.scrollable_content_region.height - 1]

        output.scroll_to(y=15, animate=False)
        await pilot.pause()
        await console.action_command("raw")
        await pilot.pause()
        assert output.scroll_y == 15
        assert last_read(output) == last_read(raw)
        raw.scroll_to(y=130, animate=False)
        await pilot.pause()
        assert last_read(output) == last_read(raw)
        assert not output.is_vertical_scroll_end
        position = last_read(output)
        console.event_number += 1
        console.write("new message")
        console.write_raw(b"new message")
        await pilot.pause()
        assert last_read(output) == last_read(raw) == position
        await pilot.press("tab", "space")
        console.write("latest")
        console.write_raw(b"latest")
        await pilot.pause()
        assert output.is_vertical_scroll_end and raw.is_vertical_scroll_end


async def test_raw_history_uses_visible_width(brain):
    app = TerminalApp(Terminal(Device("system", "user")))
    async with app.run_test(size=(276, 38)) as pilot:
        console = app.screen
        data = b"\x15soutFC 0 0 0 DRIVER\n\0"
        for _ in range(9):
            console.write_raw(data)
        await pilot.press("/", "r", "a", "w", "enter")
        await pilot.pause()
        console.write_raw(data)
        log = console.raw_log
        assert len(log.lines) == 10
        await pilot.resize_terminal(100, 38)
        await pilot.pause()
        assert len(log.lines) == 30
        assert len(log.events) == len(log.lines)
        await pilot.resize_terminal(276, 38)
        await pilot.pause()
        assert len(log.lines) == 10
