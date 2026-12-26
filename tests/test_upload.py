import asyncio
import gzip
import subprocess

import pytest

from fake_v5 import FakeV5
from pixi_v5 import ports, project, v5
from pixi_v5.cli import main
from pixi_v5.protocol import PROGRAM_ADDRESS, AfterUpload, Command, Product


@pytest.fixture
def brain(monkeypatch, tmp_path):
    monkeypatch.setattr("pixi_v5.upload.user_cache_path", lambda *args, **kwargs: tmp_path / "cache")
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
    assert main(["upload", "practice", "-DA=1", "-DA=2", "--slot", "5", "--device", "system"]) == 0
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


@pytest.fixture
def patchable(workspace):
    binary = workspace / "robot.bin"
    binary.write_bytes(b"XVX5" + bytes(28) + bytes.fromhex("08402de9") + bytes(range(256)) * 16)
    return binary


def test_file_can_use_differential_upload(patchable, pixi, brain):
    args = ["upload", "--file", str(patchable), "--slot", "5", "--after", "run"]
    assert main([*args, "--mode", "refresh"]) == 0
    assert brain.locations["slot_5.bin"][1]
    brain.events.clear()
    assert main(args) == 0
    assert brain.events == [("stop",), ("run",)]
    assert pixi.commands == []


def test_cli_mode_overrides_program_default(patchable, pixi, brain):
    with open("pixi.toml", "a") as manifest:
        manifest.write('mode = "direct"\n')

    assert main(["upload", "practice"]) == 0
    assert brain.locations["slot_3.bin"] == (PROGRAM_ADDRESS, b"")
    assert main(["upload", "practice", "--mode", "auto"]) == 0
    assert brain.locations["slot_3.bin"][1]


def test_differential_upload_and_recovery(patchable, pixi, brain):
    args = ["upload", "practice"]
    assert main(args) == 0
    first = brain.locations["slot_3.bin"][1].decode()
    assert brain.events == [("stop",), ("file", first), ("file", "slot_3.ini"), ("file", "slot_3.bin")]
    original = brain.files[first]
    brain.events.clear()
    patchable.write_bytes(patchable.read_bytes() + b"edited")
    assert main(args) == 0
    assert brain.files[first] == original
    assert brain.events == [("stop",), ("file", "slot_3.bin")]
    brain.events.clear()
    assert main(args) == 0
    assert brain.events == [("stop",), ("run",)]
    brain.events.clear()
    assert main([*args, "--name", "Changed"]) == 0
    assert brain.events == [("stop",), ("file", "slot_3.ini"), ("run",)]

    brain.files[first] = ("bin", b"unrelated", AfterUpload.NONE)
    assert main(args) == 0
    assert brain.locations["slot_3.bin"][1].decode() != first
    assert main([*args, "--mode", "refresh"]) == 0
    assert brain.locations["slot_3.bin"][1].decode() == first
    assert main([*args, "--mode", "direct"]) == 0
    assert brain.locations["slot_3.bin"] == (PROGRAM_ADDRESS, b"")
    assert gzip.decompress(brain.files["slot_3.bin"][1]) == patchable.read_bytes()


def test_failed_refresh_keeps_previous_slot(patchable, pixi, brain):
    assert main(["upload", "practice"]) == 0
    before = brain.files.copy()
    brain.nack = Command.FILE_LINK
    assert main(["upload", "practice", "--mode", "refresh"]) == 1
    assert all(brain.files[name] == value for name, value in before.items())


def test_small_edit_stays_on_pit_channel(patchable, pixi, brain, monkeypatch):
    brain.product = Product.CONTROLLER
    monkeypatch.setattr(v5, "RADIO_POLL_INTERVAL", 0)
    assert main(["upload", "practice"]) == 0
    assert ("radio", "download") in brain.events
    brain.events.clear()
    monkeypatch.setattr(v5.Connection, "download_channel", lambda self: pytest.fail("unexpected download session"))
    patchable.write_bytes(patchable.read_bytes() + b"edited")
    assert main(["upload", "practice"]) == 0
    assert brain.events == [("stop",), ("file", "slot_3.bin")]


def test_refresh_rejects_incompatible_image_before_transfer(workspace, brain):
    assert main(["upload", "--file", str(workspace / "other.bin"), "--mode", "refresh"]) == 1
    assert not brain.events


def test_large_edit_uses_download_channel(patchable, pixi, brain, monkeypatch):
    import random

    brain.product = Product.CONTROLLER
    monkeypatch.setattr(v5, "RADIO_POLL_INTERVAL", 0)
    rng = random.Random(8)
    base = patchable.read_bytes() + rng.randbytes(24000)
    patchable.write_bytes(base)
    assert main(["upload", "practice"]) == 0
    brain.events.clear()
    patchable.write_bytes(base + rng.randbytes(9000))
    assert main(["upload", "practice"]) == 0
    assert brain.events == [("radio", "download"), ("stop",), ("file", "slot_3.bin"), ("radio", "pit")]

    brain.events.clear()
    assert main(["upload", "practice"]) == 0
    assert brain.events == [("stop",), ("run",)]


def test_direct_upload_needs_no_file_queries(workspace, brain):
    brain.nack = Command.FILE_INFO
    binary = workspace / "robot.bin"
    assert main(["upload", "--file", str(binary), "--mode", "direct"]) == 0
    assert brain.events == [("stop",), ("file", "slot_1.ini"), ("file", "slot_1.bin")]
    kind, data, after = brain.files["slot_1.bin"]
    assert (kind, gzip.decompress(data), after) == ("bin", binary.read_bytes(), AfterUpload.SCREEN)
