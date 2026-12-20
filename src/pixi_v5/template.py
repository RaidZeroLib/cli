"""Render shared and platform-specific starter files."""

import shutil
from pathlib import Path


def locate(prefix: Path, package: str, template_name: str) -> Path:
    source = prefix / "share" / package / "templates" / template_name
    if not source.is_dir():
        raise ValueError(f"{package} has no installed {template_name} template at {source}")
    return source


def render_files(source: Path, root: Path, placeholders: dict[str, str]) -> None:
    """Render a template into the project, replacing existing files."""
    def replace_placeholders(text: str) -> str:
        for key, value in placeholders.items():
            text = text.replace("{{" + key + "}}", value)
        return text

    root.mkdir(parents=True, exist_ok=True)
    for entry in sorted(source.rglob("*")):
        target = root / replace_placeholders(str(entry.relative_to(source)))
        if entry.is_symlink() or target.is_symlink() or not (entry.is_file() or entry.is_dir()):
            raise ValueError(f"unsupported template entry: {entry}")
        
        if entry.is_dir():
            target.mkdir(exist_ok=True)
            continue
        
        content = entry.read_bytes()
        if b"\0" not in content:
            try:
                content = replace_placeholders(content.decode()).encode()
            except UnicodeDecodeError:
                pass
        target.write_bytes(content)
        shutil.copymode(entry, target)
