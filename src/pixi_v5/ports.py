"""Finding V5 brains and controllers among the serial ports.

A brain shows up as two serial ports: "system" (USB interface 0) for uploads and "user" (interface 2) for the
program's output. A controller shows up as one port that relays both to its paired brain over the radio.
"""

import sys
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass

import serial_asyncio
from serial.tools import list_ports

from pixi_v5.transport import Transport
from pixi_v5.v5 import Connection

VEX_VENDOR_ID = 0x2888
BRAIN_PRODUCT_ID = 0x0501
CONTROLLER_PRODUCT_ID = 0x0503
WIRELESS_TIMEOUT = 2.0


@dataclass
class Device:
    system: str
    user: str | None  # None for a controller: output comes through the system port

    @property
    def wireless(self) -> bool:
        return self.user is None

    @asynccontextmanager
    async def connect(self) -> AsyncGenerator[Connection, None]:
        """Keep the system port open for the lifetime of this connection."""
        reader, writer = await serial_asyncio.open_serial_connection(url=self.system, baudrate=115200)
        try:
            transport = Transport(reader, writer)
            connection = Connection(transport)
            if self.wireless:
                with transport.timing(timeout=WIRELESS_TIMEOUT):
                    await connection.initialize_radio()
                    yield connection
            else:
                yield connection
        finally:
            if not writer.is_closing():
                writer.transport.abort()
            await writer.wait_closed()


def _device_id(port) -> str | None:
    if sys.platform == "darwin":
        return port.device[:-1]
    return (port.location or "").partition(":")[0] or port.serial_number


def _interface(port) -> int | None:
    if sys.platform == "darwin":
        # macOS names the ports /dev/cu.usbmodem<serial>1 (system) and ...3 (user)
        return {"1": 0, "3": 2}.get(port.device[-1])
    # Linux and Windows report the location as ...:<configuration>.<interface>
    suffix = (port.location or "").partition(":")[2]
    _, separator, interface = suffix.partition(".")
    if separator and interface.isdigit():
        return int(interface)
    description = port.description or ""
    if "User" in description:
        return 2
    if "Communications" in description or "System" in description:
        return 0
    return None


def find_devices(port: str | None = None) -> list[Device]:
    devices = []
    brains = {}
    for usb in list_ports.comports():
        if usb.vid != VEX_VENDOR_ID:
            continue
        if usb.pid == CONTROLLER_PRODUCT_ID:
            devices.append(Device(usb.device, None))
        elif usb.pid == BRAIN_PRODUCT_ID:
            interfaces = brains.setdefault(_device_id(usb), {})
            interface = _interface(usb)
            if interface in (0, 2):
                if interface in interfaces:
                    raise ValueError("cannot distinguish multiple V5 brains. Connect one at a time")
                interfaces[interface] = usb.device

    for location, pair in brains.items():
        if 0 in pair and 2 in pair:
            devices.append(Device(pair[0], pair[2]))
        elif not port or port in pair.values():
            raise ValueError(f"incomplete V5 brain at {location or 'unknown USB location'}. "
                             "Reconnect it or select another device with --device")

    return devices


def find_device(port: str | None) -> Device:
    devices = find_devices(port)
    if port:
        for device in devices:
            if port in (device.system, device.user):
                return device
        raise ValueError(f"{port} is not a V5 brain or controller")
    if not devices:
        raise ValueError("no V5 brain or controller found. Connect one over USB")
    if len(devices) > 1:
        names = ", ".join(device.system for device in devices)
        raise ValueError(f"several V5 devices found ({names}); choose one with --device")
    return devices[0]
