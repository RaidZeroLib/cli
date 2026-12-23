"""Shared terminal styles for human-readable CLI output."""

from rich import box
from rich.console import Console
from rich.table import Table
from rich.theme import Theme

theme = Theme({
    "identifier": "cyan",
    "success": "green",
    "warning": "yellow",
    "error": "bold red",
    "secondary": "dim",
})

console = Console(theme=theme, markup=False, emoji=False, highlight=False)
stderr = Console(stderr=True, theme=theme, markup=False, emoji=False, highlight=False)


def listing(*columns: str) -> Table:
    table = Table(*columns, box=box.ROUNDED if console.is_terminal else None, pad_edge=console.is_terminal)
    table.columns[0].style = "identifier"
    return table
