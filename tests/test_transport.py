from unittest.mock import AsyncMock

import pytest

from fake_v5 import FakeV5
from pixi_v5 import transport
from pixi_v5.protocol import Command, CommunicationError, Nack, V5Error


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


async def test_pipeline_limits_outstanding_writes_and_drains_replies(monkeypatch):
    brain = FakeV5()
    link = transport.Transport(*brain.streams())
    receive = link._receive
    pending = []

    def track_reply(*args):
        pending.append(len(brain.events) - len(pending))
        return receive(*args)

    monkeypatch.setattr(link, "_receive", track_reply)
    await link.pipeline(Command.PROGRAM, (bytes(26) for _ in range(5)), depth=3)
    assert pending == [3, 3, 3, 2, 1]
    brain.abort()
    assert brain.reader.at_eof()


async def test_pipeline_rejects_invalid_depth():
    link = transport.Transport(*FakeV5().streams())
    with pytest.raises(ValueError, match="depth"):
        await link.pipeline(Command.PROGRAM, [], depth=0)


async def test_pipeline_rejects_reply_data():
    link = transport.Transport(*FakeV5().streams())
    with pytest.raises(V5Error, match="unexpected data"):
        await link.pipeline(Command.SYSTEM_FLAGS, [b""], depth=3)


async def test_timing_restored_after_failed_probe():
    link = transport.Transport(*FakeV5(nack=Command.SYSTEM_FLAGS).streams())
    with pytest.raises(Nack, match="SYSTEM_FLAGS"):
        with link.timing(timeout=0.25, attempts=1):
            assert (link.timeout, link.attempts) == (0.25, 1)
            await link.extended(Command.SYSTEM_FLAGS)
    assert (link.timeout, link.attempts) == (0.1, 3)


async def test_timeout_discards_partial_reply_and_retries(monkeypatch):
    brain = FakeV5()
    link = transport.Transport(*brain.streams(), timeout=0.01)
    write = brain.write

    def truncated(request):
        write(request)
        brain.replies.pop()
        monkeypatch.setattr(brain, "write", write)

    monkeypatch.setattr(brain, "write", truncated)
    await link.extended(Command.PROGRAM, bytes(26))
    assert len(brain.events) == 2


async def test_corrupt_replies_retry_up_to_limit():
    brain = FakeV5(corrupt_replies=2)
    link = transport.Transport(*brain.streams(), attempts=2)
    with pytest.raises(CommunicationError, match="PROGRAM failed after 2 attempts.*CRC"):
        await link.extended(Command.PROGRAM, bytes(26))
    assert len(brain.events) == 2

    brain.corrupt_replies = 1
    await link.extended(Command.PROGRAM, bytes(26))
    assert len(brain.events) == 4


@pytest.mark.parametrize("fault, message", [
    ("corrupt", "CRC"), ("truncated", "no complete reply"), ("stale", "reply to command"),
])
async def test_pipeline_validates_last_reply(monkeypatch, fault, message):
    brain = FakeV5()
    monkeypatch.setattr(brain, "write", len)
    brain._reply_extended(Command.FILE_WRITE, b"")
    brain._reply_extended(Command.FILE_INIT if fault == "stale" else Command.FILE_WRITE, b"")
    if fault == "corrupt":
        brain.replies[-1] ^= 1
    elif fault == "truncated":
        brain.replies.pop()

    with pytest.raises(CommunicationError, match=message):
        await transport.Transport(*brain.streams()).pipeline(Command.FILE_WRITE, [b"a", b"b"], depth=3)


async def test_closed_port_does_not_retry(monkeypatch):
    brain = FakeV5()
    link = transport.Transport(*brain.streams())
    drain = AsyncMock(side_effect=brain.abort)
    monkeypatch.setattr(brain, "drain", drain)
    with pytest.raises(ConnectionError, match="closed"):
        await link.extended(Command.PROGRAM, bytes(26))
    drain.assert_awaited_once()
