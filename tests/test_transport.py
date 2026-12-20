import pytest

from fake_v5 import FakeV5
from pixi_v5 import transport, v5


def test_crc16():
    assert transport.crc16(b"123456789") == 0x31C3


def test_encode_short_extended_packet():
    packet = transport.encode_extended(0x18, bytes([1, 0x80]) + bytes(24))
    assert packet.hex() == "c936b84756181a01800000000000000000000000000000000000000000000000" "00a6c1"


def test_encode_long_extended_packet():
    packet = transport.encode_extended(0x13, bytes(range(200)))
    assert packet[:9].hex() == "c936b847561380c800"
    assert packet[-2:].hex() == "ce59"
    assert len(packet) == 210


def test_pipeline_limits_outstanding_writes_and_drains_replies(monkeypatch):
    brain = FakeV5()
    link = transport.Transport(brain)
    receive = link._receive
    pending = []

    def track_reply(*args):
        pending.append(len(brain.events) - len(pending))
        return receive(*args)

    monkeypatch.setattr(link, "_receive", track_reply)
    link.pipeline(v5.Command.PROGRAM, (bytes(26) for _ in range(5)), depth=3)
    assert pending == [3, 3, 3, 2, 1]
    assert not brain.replies


def test_pipeline_rejects_invalid_depth():
    link = transport.Transport(FakeV5())
    with pytest.raises(ValueError, match="depth"):
        link.pipeline(v5.Command.PROGRAM, [], depth=0)


def test_pipeline_rejects_reply_data():
    link = transport.Transport(FakeV5())
    with pytest.raises(transport.V5Error, match="unexpected data"):
        link.pipeline(v5.Command.RADIO_STATUS, [b""], depth=3)


def test_timing_restored_after_failed_probe():
    link = transport.Transport(FakeV5(nack=v5.Command.RADIO_STATUS))
    with pytest.raises(transport.V5Error, match="RADIO_STATUS"):
        with link.timing(timeout=0.25, attempts=1):
            assert (link.timeout, link.attempts) == (0.25, 1)
            link.extended(v5.Command.RADIO_STATUS)
    assert (link.timeout, link.attempts) == (0.1, 3)


@pytest.mark.parametrize("pipelined", [False, True])
def test_short_write_fails_before_reading(monkeypatch, pipelined):
    brain = FakeV5()
    monkeypatch.setattr(brain, "write", lambda data: len(data) - 1)
    monkeypatch.setattr(brain, "read", lambda count: pytest.fail("unexpected read after short write"))
    link = transport.Transport(brain)
    with pytest.raises(transport.V5Error, match="incomplete serial write"):
        if pipelined:
            link.pipeline(v5.Command.PROGRAM, [bytes(26)], depth=3)
        else:
            link.extended(v5.Command.PROGRAM, bytes(26))


def test_corrupt_replies_retry_up_to_limit():
    brain = FakeV5(corrupt_replies=2)
    link = transport.Transport(brain, attempts=2)
    with pytest.raises(transport.V5Error, match="PROGRAM failed after 2 attempts.*CRC"):
        link.extended(v5.Command.PROGRAM, bytes(26))
    assert len(brain.events) == 2

    brain.corrupt_replies = 1
    link.extended(v5.Command.PROGRAM, bytes(26))
    assert len(brain.events) == 4


@pytest.mark.parametrize("fault, message", [
    ("corrupt", "CRC"), ("truncated", "ended early"), ("stale", "reply to command"),
])
def test_pipeline_validates_last_reply(monkeypatch, fault, message):
    brain = FakeV5()
    monkeypatch.setattr(brain, "write", len)
    brain._reply_extended(v5.Command.FILE_WRITE, b"")
    brain._reply_extended(v5.Command.FILE_INIT if fault == "stale" else v5.Command.FILE_WRITE, b"")
    if fault == "corrupt":
        brain.replies[-1] ^= 1
    elif fault == "truncated":
        brain.replies.pop()

    with pytest.raises(transport.V5Error, match=message):
        transport.Transport(brain).pipeline(v5.Command.FILE_WRITE, [b"a", b"b"], depth=3)
