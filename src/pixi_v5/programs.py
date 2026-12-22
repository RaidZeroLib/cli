import argparse
import json

from rich import box
from rich.table import Table

from .program import Program
from .ui import console


def add_parser(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser("programs", help="list registered robot programs")
    parser.add_argument("--json", action="store_true", help="show resolved settings and artifact paths as JSON")
    parser.set_defaults(run=run)


def _describe(key: str, program: Program) -> dict:
    upload = program.upload
    return {
        "program": key,
        "environment": program.environment,
        "target": program.target,
        "bin": program.binary.relative_to(program.root).as_posix(),
        "elf": program.elf.relative_to(program.root).as_posix(),
        "slot": upload.slot,
        "name": upload.name,
        "description": upload.description,
        "icon": upload.icon.name.lower(),
        "after": upload.after.name.lower(),
        "mode": upload.mode.value,
    }


async def run(args: argparse.Namespace) -> int:
    programs = [_describe(key, program) for key, program in Program.load_all().items()]
    if args.json:
        print(json.dumps(programs))
    elif not programs:
        console.print("No registered programs.")
    else:
        columns = ("program", "environment", "target", "slot", "after")
        table = Table(*(key.title() for key in columns), box=box.ROUNDED if console.is_terminal else None,
                      pad_edge=console.is_terminal)
        table.columns[0].style = "identifier"
        for program in programs:
            table.add_row(*(str(program[key]) for key in columns))
        console.print(table)
    return 0
