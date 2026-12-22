from types import SimpleNamespace

import pytest

from pixi_v5 import project


@pytest.fixture
def pixi(tmp_path, monkeypatch):
    """Record Pixi commands and supply local prefixes for environment lookups."""
    mock = SimpleNamespace(commands=[], temporary_prefix=tmp_path / "temporary prefix",
                           project_prefix=tmp_path / "project prefix")

    async def run(root, command, *args, capture=False):
        mock.commands.append([command, *args])
        prefix = mock.temporary_prefix if root is None else mock.project_prefix
        return bytes(prefix) if capture else b""

    monkeypatch.setattr(project, "pixi", run)
    return mock


@pytest.fixture
def manifest(tmp_path, monkeypatch):
    (tmp_path / "CMakeLists.txt").touch()
    subdir = tmp_path / "src"
    subdir.mkdir()
    monkeypatch.chdir(subdir)
    path = tmp_path / "pixi.toml"
    path.write_text("""
[workspace]
name = "MyBot"
[tool.v5.program.robot]
environment = "pros"
""")
    return path
