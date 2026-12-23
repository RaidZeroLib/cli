import argparse
import json

from . import ports
from .ui import console, listing


def add_parser(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser("devices", help="list V5 Brains and Controllers connected over USB")
    parser.add_argument("--json", action="store_true", help="show device types and serial ports as JSON")
    parser.set_defaults(run=run)


async def run(args: argparse.Namespace) -> int:
    devices = [
        {"type": "controller" if device.wireless else "brain", "system": device.system, "user": device.user}
        for device in ports.find_devices()
    ]

    if args.json:
        print(json.dumps(devices))
    elif not devices:
        console.print("No V5 devices connected over USB.")
    else:
        table = listing("Device", "System port", "User port")
        for device in devices:
            table.add_row(device["type"].title(), device["system"], device["user"] or "—")
        console.print(table)
    
    return 0
