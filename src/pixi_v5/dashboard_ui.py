"""Textual interface for the V5 terminal."""

import asyncio
import signal
import sys
from bisect import bisect_right
from collections import deque
from contextlib import aclosing, suppress
from time import monotonic

from rich.style import Style
from rich.text import Text
from textual import events
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen, Screen
from textual.selection import Selection
from textual.strip import Strip
from textual.widgets import Button, DataTable, Digits, Footer, Input, Label, OptionList, RichLog, Static
from textual.worker import WorkerCancelled

from pixi_v5.program import Program, UploadSettings
from pixi_v5.field import FieldControl, FieldControlError
from pixi_v5.protocol import CompetitionMode, ProgramSlot, V5Error
from pixi_v5.dashboard import Terminal
from pixi_v5.v5 import Connection

COMMANDS = {
    "upload": "Build and upload a project program",
    "run": "Choose a slot to start",
    "stop": "Stop the running program",
    "raw": "Toggle the raw serial panel",
    "clear": "Clear the visible history",
    "reconnect": "Reopen the selected device",
    "quit": "Close the terminal",
}


class Commands(ModalScreen[str]):
    BINDINGS = [("escape", "dismiss")]

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label("LOCAL COMMANDS   ·   Nothing typed here goes to serial")
            yield Input(value="/", placeholder="Type a command", select_on_focus=False)
            yield OptionList()
            yield Static("↑ ↓ Select    Tab Complete    Enter Choose    Esc Back")

    def on_mount(self) -> None:
        self.field = self.query_one(Input)
        self.options = self.query_one(OptionList)
        self.options.can_focus = False
        self.field.focus()
        self.field.cursor_position = 1
        self.refresh_options()

    def on_input_changed(self) -> None:
        self.refresh_options()

    def refresh_options(self) -> None:
        text = self.field.value.removeprefix("/").lower()
        choices = dict(COMMANDS)
        empty = "No matching commands or programs"
        device = self.app.terminal.device
        if device.wireless:
            choices["fc"] = "Field control"
        if text.startswith("fc ") and "fc" in choices:
            choices = {f"fc {mode}": MODES[mode][0] for mode in ("disabled", "autonomous", "driver")}
            choices["fc release"] = "Release to driver control"
        self.matches = [key for key in choices if key.lower().startswith(text)]
        self.options.clear_options()
        width = max(map(len, choices)) + 2
        self.options.add_options(
            Text.assemble((f"/{key:<{width}}", "cyan"), choices[key], no_wrap=True, overflow="ellipsis")
            for key in self.matches
        )
        if self.matches:
            self.options.highlighted = 0
        else:
            self.options.add_option(Text(empty, "dim"))

    def on_key(self, event: events.Key) -> None:
        if event.key in ("up", "down", "tab"):
            event.prevent_default()
            event.stop()
            if event.key == "up":
                self.options.action_cursor_up()
            elif event.key == "down":
                self.options.action_cursor_down()
            elif self.matches:
                self.complete(self.matches[self.options.highlighted or 0])

    def complete(self, value: str) -> None:
        self.field.value = "/" + value + (" " if value == "fc" else "")
        self.field.cursor_position = len(self.field.value)

    def on_input_submitted(self) -> None:
        if self.matches:
            self.choose(self.matches[self.options.highlighted or 0])

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if self.matches:
            self.choose(self.matches[event.option_index])

    def choose(self, value: str) -> None:
        if value == "fc":
            self.complete(value)
        else:
            self.dismiss(value)


class ProgramPicker(ModalScreen[ProgramSlot | str]):
    BINDINGS = [("escape", "dismiss")]

    def __init__(self, action: str):
        super().__init__()
        self.action = action
        self.choices: list[ProgramSlot | str] = []

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label("Run program" if self.action == "run" else "Upload program")
            yield OptionList()
            if self.action == "run":
                action = "Run disabled" if self.app.console_screen.controlling else "Run"
                yield Static(f"↑ ↓ Select    Enter or slot number {action}    Esc Cancel")
            else:
                yield Static("↑ ↓ Select    Enter Choose    Esc Cancel")

    def on_mount(self) -> None:
        self.options = self.query_one(OptionList)
        self.options.focus()
        if self.action == "upload":
            try:
                programs = Program.load_all()
            except (OSError, ValueError) as error:
                self.message_only(str(error))
                return
            if not programs:
                self.message_only("No programs registered in pixi.toml")
                return
            width = max(map(len, programs)) + 2
            for key, program in programs.items():
                self.choices.append(key)
                self.options.add_option(Text.assemble(
                    (f"{key:<{width}}", "cyan"), f"Slot {program.upload.slot} · {program.upload.after.name.lower()}"
                ))
            self.options.highlighted = 0
        else:
            self.message_only("Reading programs from the Brain…")
            if self.app.terminal.device.wireless:
                self.app.console_screen.slot_request = self
            else:
                self.run_worker(self.load_programs())

    def message_only(self, message: str) -> None:
        self.choices.clear()
        self.options.clear_options()
        self.options.add_option(Text(message, "dim"))
        self.options.disable_option_at_index(0)

    async def load_programs(self) -> None:
        try:
            async with self.app.terminal.device.connect() as connection:
                await self.read_slots(connection)
        except (OSError, V5Error) as error:
            self.message_only(str(error))

    async def read_slots(self, connection: Connection) -> None:
        slots = await connection.slots()
        running = (await connection.system_info()).current_program
        if not self.is_mounted:
            return
        if not slots:
            self.message_only("No programs installed")
            return
        self.options.clear_options()
        self.choices.extend(slots)
        rows = [Text.assemble((f"{slot.slot}   ", "cyan"), slot.name or "Unnamed program") for slot in slots]
        width = max(row.cell_len for row in rows)
        for slot, row in zip(slots, rows):
            if slot.slot == running:
                row.pad_right(width - row.cell_len)
                row.append("   ● Running", "green")
        self.options.add_options(rows)
        self.options.highlighted = 0

    def on_key(self, event: events.Key) -> None:
        for slot in self.choices:
            if isinstance(slot, ProgramSlot) and event.key == str(slot.slot):
                self.dismiss(slot)
                return

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if self.choices:
            self.dismiss(self.choices[event.option_index])


class SerialInput(ModalScreen[None]):
    BINDINGS = [("escape", "dismiss")]

    def __init__(self, console: "Console"):
        super().__init__()
        self.console_screen = console
        self.draft = ""

    def compose(self) -> ComposeResult:
        yield Input(placeholder="type to the program", select_on_focus=False)
        yield Static(" [b]enter[/] send line    [b]↑ ↓[/] history    [b]esc[/] leave input")

    def on_mount(self) -> None:
        self.index = len(self.app.history)
        self.field = self.query_one(Input)
        self.field.focus()
        self.field.cursor_position = len(self.field.value)

    def on_key(self, event: events.Key) -> None:
        if event.key in ("up", "down"):
            event.stop()
            if self.index == len(self.app.history):
                self.draft = self.field.value
            self.index = min(len(self.app.history), max(0, self.index + (1 if event.key == "down" else -1)))
            self.field.value = (self.app.history + [self.draft])[self.index]
            self.field.cursor_position = len(self.field.value)

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        line = event.value
        try:
            data = await self.app.terminal.send_line(line)
        except (OSError, ValueError) as error:
            self.notify(str(error), severity="error")
            return

        self.app.terminal.log(f"› {line}")
        self.console_screen.write_sent(line, data)
        self.app.history = (self.app.history + [line])[-100:]
        self.index = len(self.app.history)
        self.draft = ""
        self.field.value = ""


class FieldError(ModalScreen[None]):
    BINDINGS = [("escape", "dismiss")]

    def __init__(self, message: str):
        super().__init__()
        self.message = message

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label("Field control unavailable")
            yield Static(self.message, markup=False)
            yield Static("Esc Dismiss")


class Confirm(ModalScreen[bool]):
    BINDINGS = [("escape", "dismiss"), ("y", "confirm")]

    def __init__(self, prompt: str):
        super().__init__()
        self.prompt = prompt

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(self.prompt, markup=False)
            yield Static("Y Confirm    Esc Cancel")

    def action_confirm(self) -> None:
        self.dismiss(True)


class OutputLog(RichLog):
    """Keep each message line intact for selection and copying."""

    def on_mouse_down(self, event: events.MouseDown) -> None:
        if event.button == 1 and self.is_anchored:
            self.release_anchor()

    def get_selection(self, selection: Selection) -> tuple[str, str]:
        return selection.extract("\n".join(line.text for line in self.lines)), "\n"

    def render_line(self, y: int) -> Strip:
        line = super().render_line(y)
        left, top = self.scroll_offset
        selection = self.text_selection
        if selection and (span := selection.get_span(top + y)):
            start, end = span
            start = max(0, start - left)
            end = line.cell_length if end == -1 else min(line.cell_length, end - left)
            if start < end:
                selected = line.crop(start, end).apply_style(Style(reverse=True))
                line = Strip.join([line.crop(0, start), selected, line.crop(end)])
        if top + y >= len(self.lines):
            return line
        return line.apply_offsets(left, top + y)


class SerialLog(OutputLog):
    """Index visible lines by serial event so hex and decoded rows can scroll together."""

    def __init__(self, id: str, title: str):
        super().__init__(auto_scroll=False, max_lines=3000, min_width=1, id=id)
        self.border_title = title
        self.events: deque[int] = deque(maxlen=self.max_lines)

    def append(self, text: Text, event: int) -> None:
        self.events.extend([event] * (text.plain.count("\n") + 1))
        self.write(text, shrink=False)
        if self.text_selection:
            self.call_after_refresh(self.screen.update_latest)

    def on_resize(self) -> None:
        if self.id == "raw":
            self.call_after_refresh(self.screen.reflow_raw)

    def watch_scroll_y(self, old_value: float, new_value: float) -> None:
        super().watch_scroll_y(old_value, new_value)
        if self.is_mounted and round(old_value) != round(new_value):
            self.screen.sync_scroll(self)


class Upload(Screen):
    BINDINGS = [("escape", "back"), ("u", "retry")]

    def __init__(self, program: str, settings: UploadSettings):
        super().__init__()
        self.program = program
        self.settings = settings
        self.busy = False

    def compose(self) -> ComposeResult:
        yield Label(f"BUILD & UPLOAD   /   {self.program}", markup=False)
        yield OutputLog(min_width=1, max_lines=5000)
        yield Static("Esc Cancel", id="upload-status")

    def on_mount(self) -> None:
        self.action_retry()

    def action_retry(self) -> None:
        if not self.busy:
            self.busy = True
            target = f"{self.program} · slot {self.settings.slot}"
            self.app.terminal.event(f"Build and upload · {target}")
            self.worker = self.run_worker(self.upload())

    async def action_back(self) -> None:
        if self.busy:
            self.app.terminal.event("Upload cancelled")
            self.worker.cancel()
            with suppress(WorkerCancelled):
                await self.worker.wait()
        self.dismiss(False)

    async def upload(self) -> None:
        log = self.query_one(RichLog)
        footer = self.query_one("#upload-status", Static)
        footer.update("Esc Cancel")
        log.write(Text(f"Building {self.program}", "bold cyan"))
        device = self.app.terminal.device
        try:
            process = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "pixi_v5.cli", "upload", self.program, "--device", device.system,
                "--slot", str(self.settings.slot), "--after", self.settings.after.name.lower(),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            )
            try:
                async for line in process.stdout:
                    log.write(Text.from_ansi(line.decode(errors="replace").rstrip()))
                if await process.wait():
                    raise ValueError("Build or upload failed")
            finally:
                if process.returncode is None:
                    with suppress(ProcessLookupError):
                        process.send_signal(signal.SIGINT)
                    await process.communicate()
        except (ValueError, OSError) as error:
            self.app.terminal.event(f"Build or upload failed · {self.program}")
            log.write(Text(str(error), "bold red"))
            footer.update("U Retry    Esc Back")
            self.busy = False
            return
        self.busy = False
        self.dismiss(True)


MODES = {
    "none": ("NO FIELD CONTROL", "#b0b0b0"),
    "unknown": ("FIELD STATE UNKNOWN", "yellow"),
    "disabled": ("DISABLED", "#808080"),
    "autonomous": ("AUTONOMOUS", "#1e90ff"),
    "driver": ("DRIVER CONTROL", "#00cd00"),
}


class Console(Screen):
    BINDINGS = [
        ("slash", "commands", "Commands"),
        ("space", "latest"),
        ("enter", "serial", "Type to program"),
        ("u", "command('upload')", "Upload"),
        ("r", "command('run')", "Run"),
        ("x", "stop", "Stop"),
        ("c", "clear", "Clear"),
        ("q", "quit", "Quit"),
        ("a", "field('autonomous')"),
        ("s", "field('disabled')"),
        ("d", "field('driver')"),
    ]

    def compose(self) -> ComposeResult:
        yield Static(id="status")
        if self.supports_field:
            with Horizontal(id="top"):
                with Vertical(id="mode"):
                    yield Label(id="mode-name")
                    yield Label("[b]a[/] autonomous · [b]s[/] disable · [b]d[/] driver")
                yield Digits("-:--.-", id="clock")
        with Horizontal(id="main"):
            yield SerialLog("output", "program output")
            raw = SerialLog("raw", "raw serial")
            raw.display = self.app.raw
            yield raw
            if self.supports_field:
                runs = DataTable(cursor_type="none", zebra_stripes=True)
                runs.border_title = "runs"
                runs.can_focus = False
                yield runs
            self.latest = Button("↓ Jump to latest", id="latest", action="screen.latest", compact=True)
            self.latest.can_focus = False
            self.latest.display = False
            yield self.latest
        if not self.supports_field:
            prompt = Button("Click or press Enter to type to the program", id="input-hint", action="screen.serial")
            prompt.can_focus = False
            yield prompt
        yield Footer()

    def on_mount(self) -> None:
        self.event_number = 0
        self.syncing = False
        self.output = self.query_one("#output", SerialLog)
        self.raw_log = self.query_one("#raw", SerialLog)
        self.raw_width = 0
        self.raw_history = deque(maxlen=self.raw_log.max_lines)
        self.raw_log.anchor()
        self.layout_logs()
        self.output.focus()
        self.output.anchor()
        self.status = "Connecting"
        self.enabled_at = None
        self.mode = "none"
        if self.supports_field:
            self.clock = self.query_one(Digits)
            self.show_mode()
            self.query_one(DataTable).add_columns("#", "mode", "length")
            self.set_interval(0.1, self.tick)
        self.start()

    @property
    def supports_field(self) -> bool:
        device = self.app.terminal.device
        return device.wireless

    def on_resize(self) -> None:
        self.layout_logs()

    def layout_logs(self) -> None:
        self.raw_log.display = self.app.raw
        self.call_after_refresh(self.update_latest)
        if self.supports_field:
            # Reserve two 48-column logs before showing the 30-column history.
            self.query_one(DataTable).display = not self.app.raw or self.size.width >= 2 * 48 + 30

    def tick(self) -> None:
        if self.enabled_at is not None:
            seconds = monotonic() - self.enabled_at
            minutes, tenths = divmod(int(seconds * 10), 600)
            self.clock.update(f"{minutes}:{tenths // 10:02}.{tenths % 10}")

    def show_mode(self) -> None:
        title, color = MODES[self.mode]
        self.query_one("#mode-name", Label).update(f"[{color}]■ {title}[/]")
        self.clock.styles.color = color

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "serial":
            return not self.supports_field
        if action == "field":
            return self.supports_field
        return super().check_action(action, parameters)

    def action_field(self, mode: str) -> None:
        if self.supports_field and self.status == "Listening":
            self.pending_action = mode

    @property
    def controlling(self) -> bool:
        field = self.app.terminal.field
        return field is not None and field.active

    async def poll_field(self, field: FieldControl) -> None:
        try:
            request, self.slot_request = self.slot_request, None
            if request is not None:
                await request.read_slots(field.connection)

            action, self.pending_action = self.pending_action, None
            if isinstance(action, ProgramSlot):
                if field.active and self.mode != "disabled":
                    await field.set_mode(CompetitionMode.DISABLED)
                    self.record_mode("disabled")
                await field.connection.run_program(action.slot)
                self.marker(f"Started slot {action.slot}")
                # A program switch can briefly report an idle Brain.
                self.starting_slot = action.slot if field.active else None
            elif action is None:
                if not field.active or monotonic() < self.next_poll:
                    return
                self.next_poll = monotonic() + 0.5
                current = (await field.connection.system_info()).current_program
                if current == self.starting_slot:
                    self.starting_slot = None
                elif not current and self.starting_slot is None:
                    await field.release()
                    self.record_mode("none")
            elif action == "stop":
                await field.connection.stop_program()
                self.starting_slot = None
                self.next_poll = 0
            elif action == "release":
                await field.release()
                self.starting_slot = None
                self.record_mode("none")
            else:
                current = (await field.connection.system_info()).current_program
                if self.starting_slot is not None and current != self.starting_slot:
                    raise FieldControlError(f"Waiting for slot {self.starting_slot} to start")
                if not 1 <= current <= 8:
                    raise FieldControlError("Field control requires a running user program")
                self.starting_slot = None
                await field.set_mode(CompetitionMode[action.upper()])
                self.record_mode(action)
        except FieldControlError as error:
            if not field.active and self.mode != "none":
                self.starting_slot = None
                self.record_mode("unknown")
            self.marker(str(error))
            self.app.push_screen(FieldError(str(error)))

    def record_mode(self, mode: str) -> None:
        if self.enabled_at is not None:
            self.tick()
            previous = self.mode
            runs = self.query_one(DataTable)
            runs.add_row(str(runs.row_count + 1), Text(previous, MODES[previous][1]),
                         f"{monotonic() - self.enabled_at:.1f} s")
            runs.scroll_end(animate=False)
        self.mode = mode
        self.enabled_at = monotonic() if mode in ("autonomous", "driver") else None
        self.show_mode()
        self.tick()
        self.marker(MODES[mode][0])

    def start(self) -> None:
        self.app.terminal.closing = False
        self.pending_action: ProgramSlot | str | None = None
        self.starting_slot: int | None = None
        self.next_poll = 0
        self.slot_request: ProgramPicker | None = None
        self.reader = self.run_worker(self.stream())

    async def suspend_reader(self) -> None:
        if self.supports_field:
            self.pending_action = None
            self.app.terminal.closing = True
        else:
            self.reader.cancel()
        with suppress(WorkerCancelled):
            await self.reader.wait()
        if self.mode not in ("none", "unknown") and self.status != "Disconnected":
            self.record_mode("none")

    def update_status(self) -> None:
        terminal = self.app.terminal
        device = terminal.device
        status = Text.assemble(("pixi v5 terminal  ", "bold"))
        link = f"controller {device.system} → radio" if device.wireless else f"brain {device.system} (USB)"
        status.append("● ", "red" if self.status == "Disconnected" else "green")
        status.append(link)
        if self.status == "Disconnected":
            status.append(" · disconnected", "red")
        if self.app.raw:
            status.append(" · HEX", "cyan")
        if terminal.recording:
            status.append(f" · output: {terminal.recording.name}", "dim")
        if terminal.session:
            status.append(f" · log: {terminal.session.name}", "dim")
        self.query_one("#status", Static).update(status)

    def write(self, message: str, style: str = "") -> None:
        stamp = self.app.terminal.timestamp() + " "
        text = Text.from_ansi(message) if "\x1b" in message else Text(message, style)
        self.output.append(Text.assemble((stamp, "dim"), text), self.event_number)

    def write_sent(self, line: str, data: bytes) -> None:
        self.event_number += 1
        self.write(f"› {line}", "magenta")
        self.write_raw(data, sent=True)

    def write_raw(self, data: bytes, *, sent: bool = False) -> None:
        stamp = self.app.terminal.timestamp() + ("›" if sent else " ")
        entry = (self.event_number, stamp, data, sent)
        self.raw_history.append(entry)
        if self.app.raw and self.raw_width:
            self.render_raw(*entry)

    def align_raw(self) -> None:
        self.syncing = False
        self.sync_scroll(self.output)

    def reflow_raw(self) -> None:
        width = self.raw_log.scrollable_content_region.width
        if not self.app.raw or not width or width == self.raw_width:
            return
        self.syncing = True
        self.raw_width = width
        self.raw_log.events.clear()
        self.raw_log.clear()

        # Skip chunks that would immediately scroll out of the raw log's history.
        remaining = self.raw_log.max_lines
        recent = []
        for entry in reversed(self.raw_history):
            recent.append(entry)
            _, stamp, data, _ = entry
            count = self.raw_bytes_per_row(stamp)
            remaining -= (len(data) + count - 1) // count
            if remaining <= 0:
                break
        for entry in reversed(recent):
            self.render_raw(*entry)
        self.call_after_refresh(self.align_raw)

    def raw_bytes_per_row(self, stamp: str) -> int:
        width = self.raw_width - len(stamp)
        # Each byte needs two hex digits, a space and an ASCII cell. Separate groups of eight.
        count = max(1, (width - 3) // 4)
        while 4 * count + 3 + (count - 1) // 8 > width and count > 1:
            count -= 1
        if count >= 4:
            count -= count % 4
        return count

    def render_raw(self, event: int, stamp: str, data: bytes, sent: bool) -> None:
        count = self.raw_bytes_per_row(stamp)
        hex_width = 3 * count - 1 + (count - 1) // 8

        text = Text.assemble((stamp, "magenta" if sent else "dim"))
        for offset in range(0, len(data), count):
            if offset:
                text.append("\n" + " " * len(stamp))
            row = data[offset:offset + count]
            digits = "  ".join(row[i:i + 8].hex(" ") for i in range(0, len(row), 8))
            chars = "".join(chr(byte) if 32 <= byte <= 126 else "." for byte in row)
            text.append(digits.ljust(hex_width), "magenta" if sent else "cyan")
            text.append(f"  │{chars:<{count}}│")
        self.raw_log.append(text, event)

    def marker(self, message: str) -> None:
        self.app.terminal.event(message)
        self.write(f"── {message} ──", "bold yellow")

    async def stream(self) -> None:
        terminal = self.app.terminal
        self.status = "Listening"
        self.update_status()
        try:
            async with aclosing(terminal.receive(self.poll_field)) as data:
                async for chunk in data:
                    self.event_number += 1
                    if chunk:
                        self.write_raw(chunk)
                    for stream, payload in terminal.decode(chunk, raw=False):
                        text = payload.decode(errors="replace").rstrip("\r\n")
                        color = {b"serr": "red", b"kdbg": "yellow"}.get(stream, "")
                        self.write(text, color)
                    await asyncio.sleep(0)
        except (OSError, V5Error) as error:
            if self.supports_field:
                self.record_mode("unknown")
                self.marker("Check for a persistent field override before starting a program")
            self.status = "Disconnected"
            if isinstance(self.app.screen, ProgramPicker):
                self.app.screen.message_only("Reconnect to list programs")
            self.update_status()
            self.marker(f"Disconnected · {error} · /reconnect to retry")

    def action_commands(self) -> None:
        self.app.push_screen(Commands(), self.action_command)

    def action_serial(self) -> None:
        self.app.push_screen(SerialInput(self))

    def update_latest(self) -> None:
        self.latest.display = not self.output.is_vertical_scroll_end or (
            self.app.raw and not self.raw_log.is_vertical_scroll_end
        )

    def sync_scroll(self, source: SerialLog) -> None:
        self.update_latest()
        if self.syncing or not self.app.raw or not source.events:
            return
        target = self.raw_log if source is self.output else self.output
        self.syncing = True
        try:
            if source.is_vertical_scroll_end:
                target.scroll_end(animate=False, immediate=True, x_axis=False)
            else:
                # Align the last visible event, even when one message spans several hex rows.
                bottom = min(len(source.events), source.scroll_offset.y + source.scrollable_content_region.height)
                end = bisect_right(target.events, source.events[bottom - 1])
                target.scroll_to(y=max(0, end - target.scrollable_content_region.height), animate=False)
        finally:
            self.syncing = False

    def action_latest(self) -> None:
        self.clear_selection()
        for log in (self.output, self.raw_log):
            log.scroll_end(animate=False, immediate=True)

    def action_clear(self) -> None:
        self.raw_history.clear()
        for log in (self.output, self.raw_log):
            log.events.clear()
            log.clear()
        self.latest.display = False

    async def action_quit(self) -> None:
        await self.app.action_quit()

    async def action_stop(self) -> None:
        await self.control("stop")

    async def action_command(self, value: str | None) -> None:
        if not value:
            return
        command, _, arg = value.partition(" ")
        if self.controlling and command in ("upload", "reconnect"):
            self.notify("Use /fc release or stop the program first", severity="warning")
            return
        if command == "raw":
            self.app.raw = not self.app.raw
            self.raw_width = 0
            self.syncing = self.app.raw
            self.layout_logs()
            if self.app.raw:
                self.call_after_refresh(self.reflow_raw)
            else:
                self.output.focus()
            self.update_status()
        elif command == "fc" and arg == "release":
            if not self.app.terminal.field:
                self.notify("Reconnect the controller first", severity="warning")
                return

            def release(yes: bool | None) -> None:
                if yes:
                    self.pending_action = "release"

            self.app.push_screen(Confirm("Release field control? Driver control may start or restart."), release)
        elif command == "fc":
            self.action_field(arg)
        elif command == "reconnect":
            await self.suspend_reader()
            self.marker("Reconnecting")
            self.start()
        elif command in ("run", "upload"):
            if self.status == "Disconnected":
                self.notify("Reconnect before running or uploading a program", severity="error")
                return
            self.app.push_screen(ProgramPicker(command), self.select_program)
        else:
            await self.run_action(command)

    async def select_program(self, choice: ProgramSlot | str | None) -> None:
        if choice is None:
            return
        if isinstance(choice, ProgramSlot):
            if self.supports_field:
                self.pending_action = choice
            else:
                await self.control("run", str(choice.slot))
            return

        try:
            settings = Program.load(choice).upload
        except (ValueError, OSError) as error:
            self.notify(str(error), severity="error")
            return

        async def confirmed(yes: bool | None) -> None:
            if yes:
                await self.control("upload", choice, settings)

        prompt = f"Upload {choice} to slot {settings.slot}? After upload: {settings.after.name.lower()}"
        self.app.push_screen(Confirm(prompt), confirmed)

    async def control(self, command: str, arg: str = "", settings: UploadSettings | None = None) -> None:
        if self.controlling:
            if command == "stop":
                self.pending_action = "stop"
            else:
                self.notify("Use /fc release or stop the program first", severity="warning")
            return
        await self.suspend_reader()
        if self.status == "Disconnected" and command != "stop":
            self.notify("Reconnect before running or uploading a program", severity="error")
            return
        if command == "upload":
            assert settings is not None
            self.app.push_screen(Upload(arg, settings), self.resume_after_upload)
            return
        terminal = self.app.terminal
        try:
            async with terminal.device.connect() as connection:
                if command == "stop":
                    await connection.stop_program()
                else:
                    if not await connection.file_metadata(f"slot_{arg}.bin"):
                        raise ValueError(f"Slot {arg} is empty")
                    await connection.run_program(int(arg))
            self.marker(f"Started slot {arg}" if command == "run" else "Stopped")
        except (OSError, ValueError, V5Error) as error:
            self.marker(str(error))
        finally:
            self.start()

    def resume_after_upload(self, success: bool) -> None:
        self.marker("Upload complete" if success else "Returned from upload")
        self.start()


class TerminalApp(App):
    TITLE = "pixi v5 terminal"
    CSS = """
    #status, Upload Label { height: 1; width: 100%; background: $panel; padding: 0 1; }
    #top { height: 7; padding: 1 2 0 2; }
    #mode { width: 1fr; }
    #mode-name { text-style: bold; margin-bottom: 1; }
    #clock { width: auto; }
    #main { height: 1fr; layers: logs controls; align: center bottom; }
    #latest { layer: controls; margin-bottom: 1; background: $accent; color: $text; }
    RichLog, DataTable {
        height: 1fr; width: 1fr; border: round $panel-lighten-2; border-title-color: $text-muted;
    }
    #output, #raw { scrollbar-size-horizontal: 0; }
    #raw { min-width: 48; max-width: 60%; scrollbar-gutter: stable; }
    DataTable { width: 30; max-width: 35%; }
    #input-hint { width: 100%; height: 3; text-align: left; border: tall $panel-lighten-2; background: $panel; color: $text-muted; padding: 0 1; }
    #input-hint:hover { border: tall $accent; color: $text; }
    ModalScreen { align: center middle; background: $background 60%; }
    ModalScreen Vertical {
        width: 76; max-width: 100%; height: auto; max-height: 100%;
        background: $panel; border: round $accent; padding: 0 1;
    }
    SerialInput { align: center bottom; background: transparent; }
    SerialInput Static, Upload #upload-status { height: 1; background: $panel; }
    ModalScreen Label { text-style: bold; }
    Input { border: tall $panel-lighten-2; }
    Input:focus { border: tall $accent; }
    OptionList { height: 9; border: none; background: $panel; }
    """

    def __init__(self, terminal: Terminal, raw: bool = False):
        super().__init__()
        self.terminal = terminal
        self.raw = raw
        self.history = []

    ENABLE_COMMAND_PALETTE = False

    def on_mount(self) -> None:
        self.console_screen = Console()
        self.push_screen(self.console_screen)

    async def action_quit(self) -> None:
        await self.console_screen.suspend_reader()
        if self.console_screen.mode == "unknown":
            self.exit(message="Field state unknown. Check the controller before starting another program.")
        else:
            self.exit()
