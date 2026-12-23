from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from fake_v5 import FakeV5
from pixi_v5 import ports
from pixi_v5.protocol import Product, SystemFlags


def test_multiple_brains_use_physical_usb_location(monkeypatch):
    def port(name, location):
        return SimpleNamespace(device=name, location=location, vid=ports.VEX_VENDOR_ID, pid=ports.BRAIN_PRODUCT_ID)

    devices = [port("ACM0", "1-1:1.0"), port("ACM1", "1-2:1.0"),
               port("ACM2", "1-2:1.2"), port("ACM3", "1-1:1.2")]
    monkeypatch.setattr(ports.sys, "platform", "linux")
    monkeypatch.setattr(ports.list_ports, "comports", lambda: devices)
    with pytest.raises(ValueError, match="--device"):
        ports.find_device(None)
    assert ports.find_device("ACM2") == ports.Device("ACM1", "ACM2")


def test_usb_hub_port_number_is_not_an_interface(monkeypatch):
    monkeypatch.setattr(ports.sys, "platform", "win32")
    assert ports._interface(SimpleNamespace(location="1-1.3", description="System")) == 0
    assert ports._interface(SimpleNamespace(location="1-1.3:x.2", description="")) == 2


def test_incomplete_brain_does_not_silently_select_controller(monkeypatch):
    monkeypatch.setattr(ports.sys, "platform", "linux")
    devices = [
        SimpleNamespace(device="system", location="1-1:1.0", vid=ports.VEX_VENDOR_ID, pid=ports.BRAIN_PRODUCT_ID),
        SimpleNamespace(device="radio", vid=ports.VEX_VENDOR_ID, pid=ports.CONTROLLER_PRODUCT_ID),
    ]
    monkeypatch.setattr(ports.list_ports, "comports", lambda: devices)
    with pytest.raises(ValueError, match="incomplete"):
        ports.find_device(None)
    assert ports.find_device("radio").wireless


async def test_connect_releases_system_port_on_error(monkeypatch):
    reader, writer = FakeV5().streams()
    writer.abort = Mock()
    writer.wait_closed = AsyncMock()
    connect = AsyncMock(return_value=(reader, writer))
    monkeypatch.setattr(ports.serial_asyncio, "open_serial_connection", connect)
    with pytest.raises(OSError, match="upload failed"):
        async with ports.Device("system", "user").connect():
            writer.transport.abort.assert_not_called()
            raise OSError("upload failed")
    writer.transport.abort.assert_called_once()
    writer.wait_closed.assert_awaited_once()


async def test_controller_timing_is_scoped_to_connection(monkeypatch):
    controller = FakeV5(product=Product.CONTROLLER)
    controller.flags |= SystemFlags.DOWNLOAD
    streams = controller.streams()
    link = ports.Transport(*streams, timeout=0.3)
    monkeypatch.setattr(ports, "Transport", lambda reader, writer: link)
    monkeypatch.setattr(ports.serial_asyncio, "open_serial_connection", AsyncMock(return_value=streams))

    async with ports.Device("radio", None).connect() as connection:
        assert link.timeout == ports.WIRELESS_TIMEOUT
        assert connection.on_download_channel
    assert link.timeout == 0.3
    assert not controller.events
