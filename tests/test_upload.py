import asyncio
import gzip
import subprocess

import pytest

from fake_v5 import FakeV5
from pixi_v5 import ports, project, v5
from pixi_v5.cli import main
from pixi_v5.protocol import AfterUpload, Command, Product


@pytest.fixture
def brain(monkeypatch):
    brain = FakeV5()

    def devices(port):
        user = None if brain.product == Product.CONTROLLER else "user"
        return [ports.Device("system", user)]

    monkeypatch.setattr(ports, "find_devices", devices)

    async def connect(url, baudrate):
        assert url == "system"
        return brain.streams()

    monkeypatch.setattr(ports.serial_asyncio, "open_serial_connection", connect)
    return brain


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    (tmp_path / "CMakeLists.txt").touch()
    (tmp_path / "pixi.toml").write_text("""
[tool.v5.program.practice]
environment = "custom"
target = "robot"
name = "Practice"
description = "Test bot"
icon = "pizza"
slot = 3
after = "run"
""")
    folder = tmp_path / "build/custom/programs"
    folder.mkdir(parents=True)
    (folder / "other.bin").write_bytes(b"unrelated")
    (folder / "robot.bin").write_bytes(b"selected")
    monkeypatch.chdir(tmp_path)
    return folder


def test_upload_builds_selected_target_and_overrides_slot(workspace, pixi, brain):
    assert main(["upload", "practice", "-DA=1", "-DA=2", "--slot", "5", "--port", "system"]) == 0
    assert pixi.commands == [["run", "-e", "custom", "v5-cmake", "build", "robot", "-DA=1", "-DA=2"]]
    _, binary, after = brain.files["slot_5.bin"]
    assert gzip.decompress(binary) == b"selected"
    assert after == AfterUpload.RUN
    ini = brain.files["slot_5.ini"][1]
    assert b"name=Practice\nslot=4\nicon=USER003x.bmp" in ini
    assert b"ide=pixi-v5\n" in ini
    assert b"description=Test bot\n" in ini


def test_file_bypasses_workspace_and_build(workspace, pixi, brain):
    assert main(["upload", "--file", str(workspace / "other.bin")]) == 0
    assert pixi.commands == []
    assert gzip.decompress(brain.files["slot_1.bin"][1]) == b"unrelated"
    assert b"name=other\nslot=0\nicon=USER011x.bmp" in brain.files["slot_1.ini"][1]


def test_failed_build_never_uploads_stale_binary(workspace, monkeypatch, brain):
    async def fail(*args):
        raise subprocess.CalledProcessError(7, args)

    monkeypatch.setattr(project, "pixi", fail)
    assert main(["upload", "practice"]) == 7
    assert brain.events == []


def test_missing_and_empty_files_stop_before_transfer(tmp_path, brain, capsys):
    path = tmp_path / "robot.bin"
    assert main(["upload", "--file", str(path)]) == 1
    path.touch()
    assert main(["upload", "--file", str(path)]) == 1
    assert "empty program binary" in capsys.readouterr().err
    assert brain.events == []


def test_reports_device_error(workspace, brain, capsys):
    brain.nack = 0x18
    assert main(["upload", "--file", str(workspace / "robot.bin")]) == 1
    assert "program CRC error" in capsys.readouterr().err
    assert not brain.files


def test_preserves_name_and_allows_empty_description(workspace, pixi, brain, capsys):
    name = "Long program name for a competition"
    assert main(["upload", "practice", "--name", name, "--description", "", "--icon", "x", "--after", "none"]) == 0
    assert brain.files["slot_3.bin"][2] == AfterUpload.NONE
    ini = brain.files["slot_3.ini"][1].decode()
    assert f"name={name}\n" in ini
    assert "icon=USER001x.bmp\n" in ini
    assert "description=\n" in ini
    assert f"Uploaded {name} to slot 3" in capsys.readouterr().out


def test_unpaired_controller_cancels_build(workspace, monkeypatch, brain, capsys):
    brain.product = Product.CONTROLLER
    brain.paired = False
    cancelled = False

    async def build(*args):
        nonlocal cancelled
        try:
            await asyncio.wait_for(asyncio.Event().wait(), timeout=2)
        finally:
            cancelled = True

    monkeypatch.setattr(project, "pixi", build)
    assert main(["upload", "practice"]) == 1
    assert "not connected to a brain" in capsys.readouterr().err
    assert cancelled
    assert not brain.events


def test_build_failure_during_radio_switch_restores_pit(workspace, monkeypatch, brain):
    brain.product = Product.CONTROLLER
    switching = asyncio.Event()

    async def wait_for_radio(self):
        switching.set()
        await asyncio.wait_for(asyncio.Event().wait(), timeout=2)

    async def fail(*args):
        await asyncio.wait_for(switching.wait(), timeout=1)
        raise subprocess.CalledProcessError(7, args)

    monkeypatch.setattr(v5.Connection, "_wait_for_download_channel", wait_for_radio)
    monkeypatch.setattr(project, "pixi", fail)
    assert main(["upload", "practice"]) == 7
    assert brain.events == [("radio", "download"), ("radio", "pit")]


def test_direct_upload_needs_no_file_queries(workspace, brain):
    brain.nack = Command.FILE_INFO
    binary = workspace / "robot.bin"
    assert main(["upload", "--file", str(binary)]) == 0
    assert brain.events == [("stop",), ("file", "slot_1.ini"), ("file", "slot_1.bin")]
    kind, data, after = brain.files["slot_1.bin"]
    assert (kind, gzip.decompress(data), after) == ("bin", binary.read_bytes(), AfterUpload.SCREEN)
