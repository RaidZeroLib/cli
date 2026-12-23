import json

from pixi_v5 import ports
from pixi_v5.cli import main


def test_devices_lists_usb_ports(monkeypatch, capsys):
    devices = [ports.Device("COM1", "COM2"), ports.Device("COM3", None)]
    monkeypatch.setattr(ports, "find_devices", lambda: devices)

    assert main(["devices"]) == 0
    assert [line.split() for line in capsys.readouterr().out.splitlines()] == [
        ["Device", "System", "port", "User", "port"],
        ["Brain", "COM1", "COM2"],
        ["Controller", "COM3", "—"],
    ]

    assert main(["devices", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == [
        {"type": "brain", "system": "COM1", "user": "COM2"},
        {"type": "controller", "system": "COM3", "user": None},
    ]


def test_no_devices(monkeypatch, capsys):
    monkeypatch.setattr(ports, "find_devices", lambda: [])
    assert main(["devices"]) == 0
    assert "No V5 devices" in capsys.readouterr().out
    assert main(["devices", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == []
