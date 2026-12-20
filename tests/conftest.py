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
