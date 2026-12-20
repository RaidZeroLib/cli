import gzip
import random
from contextlib import nullcontext

import pytest

from fake_v5 import FakeV5
from pixi_v5 import v5

# Expected values computed with pros-cli 3.5.6's implementation of the same protocol


def test_crc32():
    assert v5.crc32(b"123456789") == 0x89A1897F
    assert v5.crc32(bytes(range(256)) * 4) == 0x91566C1B


def test_upload_to_brain():
    brain = FakeV5()
    binary = bytes(range(256)) * 40 + b"end"
    v5.upload_program(v5.Connection(brain), binary, slot=3, name="robot",
                      ide="PROS", icon="USER011x.bmp", description="test")

    assert brain.events == [("stop",), ("file", "slot_3.ini"), ("file", "slot_3.bin")]
    kind, data, after = brain.files["slot_3.bin"]
    assert (kind, gzip.decompress(data), after) == ("bin", binary, v5.AfterUpload.SCREEN)
    kind, ini, _ = brain.files["slot_3.ini"]
    assert kind == "ini"
    assert "ide=PROS\n" in ini.decode()
    assert "name=robot\nslot=2\n" in ini.decode()


@pytest.mark.parametrize("window, chunk", [(512, 512), (515, 512), (8192, 4096)])
def test_write_uses_aligned_window_up_to_4096(window, chunk):
    brain = FakeV5()
    brain.window = window
    v5.Connection(brain).write_file("robot.bin", bytes(chunk + 1), "bin")
    assert brain.writes == [chunk, 4]


def test_upload_over_controller_uses_download_channel(monkeypatch):
    controller = FakeV5(product=v5.Product.CONTROLLER)
    polls = []

    def wait(seconds):
        polls.append(seconds)
        controller.corrupt_replies = int(len(polls) == 1)
        controller.channel = 5 if len(polls) >= 3 else 9

    monkeypatch.setattr(v5.time, "sleep", wait)
    v5.upload_program(v5.Connection(controller), random.Random(8).randbytes(1024), slot=1, name="robot",
                      ide="PROS", icon="USER011x.bmp", after=v5.AfterUpload.RUN)

    assert len(polls) == 3
    assert controller.writes[1:4] == [168] * 3
    assert controller.events[0] == ("radio", "download")
    assert controller.events[-1] == ("radio", "pit")
    assert controller.files["slot_1.bin"][2] == v5.AfterUpload.RUN


def test_upload_needs_paired_controller():
    with pytest.raises(v5.V5Error, match="not connected to a brain"):
        v5.upload_program(v5.Connection(FakeV5(product=v5.Product.CONTROLLER, paired=False)), b"x", 1, "robot",
                          ide="PROS", icon="USER011x.bmp")


def test_reads_output_over_controller():
    controller = FakeV5(product=v5.Product.CONTROLLER)
    controller.output = b"\x09soutready\0"
    assert v5.Connection(controller).read_user_output() == b"\x09soutready\0"


def test_reconnect_failure_restores_radio_and_timeout(monkeypatch):
    controller = FakeV5(product=v5.Product.CONTROLLER)
    connection = v5.Connection(controller, timeout=0.3)
    clock = [0]
    monkeypatch.setattr(v5.time, "monotonic", lambda: clock[0])

    def wait(seconds):
        clock[0] += seconds
        controller.channel = 9

    monkeypatch.setattr(v5.time, "sleep", wait)
    with pytest.raises(v5.V5Error, match="did not reconnect"):
        with connection.download_channel():
            pytest.fail("controller did not reconnect")
    assert controller.events == [("radio", "download"), ("radio", "pit")]
    assert connection._transport.timeout == 0.3


@pytest.mark.parametrize("window, capacity", [(0, 100), (512, 1)])
def test_invalid_transfer_reply_stops_before_writing(monkeypatch, window, capacity):
    connection = v5.Connection(FakeV5())

    def initialize(command, *args, **kwargs):
        assert command == v5.Command.FILE_INIT
        return window.to_bytes(2, "little") + capacity.to_bytes(4, "little") + bytes(4)

    monkeypatch.setattr(connection._transport, "extended", initialize)
    with pytest.raises(v5.V5Error, match="transfer window|insufficient space"):
        connection.write_file("robot.bin", b"program", "bin")


def test_small_window_on_existing_download_channel():
    controller = FakeV5(product=v5.Product.CONTROLLER)
    controller.window = 256
    controller.channel = 5
    connection = v5.Connection(controller)
    with connection.download_channel():
        connection.write_file("test.bin", bytes(1025), "bin")
    assert controller.writes == [256] * 4 + [4]
    assert controller.events == [("file", "test.bin")]


@pytest.mark.parametrize("fallback_fails", [False, True])
def test_wireless_retry_restarts_file_sequentially(monkeypatch, fallback_fails):
    controller = FakeV5(product=v5.Product.CONTROLLER)
    original = controller._handle

    def handle(command, payload):
        if command == v5.Command.FILE_INIT and controller.writes and fallback_fails:
            controller.nack = v5.Command.FILE_WRITE
        if command == v5.Command.FILE_WRITE and not controller.writes:
            controller.corrupt_replies = 1
        return original(command, payload)

    monkeypatch.setattr(controller, "_handle", handle)
    monkeypatch.setattr(v5.time, "sleep", lambda _: None)
    data = bytes(range(256)) * 4
    connection = v5.Connection(controller)
    expected = pytest.raises(v5.V5Error, match="FILE_WRITE failed") if fallback_fails else nullcontext()
    with expected, connection.download_channel():
        connection.write_file("test.bin", data, "bin", v5.AfterUpload.RUN)
    if fallback_fails:
        assert controller.writes == [168] * 3
        assert not controller.files
    else:
        assert controller.writes == [168, 168, 168, 512, 512]
        assert controller.files["test.bin"] == ("bin", data, v5.AfterUpload.RUN)


@pytest.mark.parametrize("upload_failed", [False, True])
def test_restore_error_warns_without_changing_upload_result(monkeypatch, caplog, upload_failed):
    controller = FakeV5(product=v5.Product.CONTROLLER)
    connection = v5.Connection(controller, timeout=0.3)
    monkeypatch.setattr(v5.time, "sleep", lambda _: None)

    expected = pytest.raises(v5.V5Error, match="write failed") if upload_failed else nullcontext()
    with expected, connection.download_channel():
        controller.nack = v5.Command.RADIO
        if upload_failed:
            raise v5.V5Error("write failed")

    assert "Could not restore the pit channel" in caplog.text
    assert connection._transport.timeout == 0.3
    connection.write_file("test.bin", bytes(1024), "bin")
    assert controller.writes == [512, 512]


def test_nested_download_keeps_outer_pipeline_active(monkeypatch):
    controller = FakeV5(product=v5.Product.CONTROLLER)
    connection = v5.Connection(controller)
    monkeypatch.setattr(v5.time, "sleep", lambda _: None)
    with connection.download_channel():
        with connection.download_channel():
            assert controller.channel == 5
        connection.write_file("test.bin", bytes(672), "bin")
    assert controller.writes == [168] * 4
    assert controller.events == [("radio", "download"), ("file", "test.bin"), ("radio", "pit")]
