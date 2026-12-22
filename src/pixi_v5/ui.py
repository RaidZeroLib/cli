"""Shared terminal styles for human-readable CLI output."""

from rich.console import Console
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
