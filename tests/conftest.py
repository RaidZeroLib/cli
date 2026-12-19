import subprocess
from types import SimpleNamespace

import pytest

from pixi_v5 import project

@pytest.fixture
def platform(tmp_path, monkeypatch):
    """Use local template and platform prefixes while exercising the real renderer."""
    base = tmp_path / "templates prefix"
    templates = base / "share/v5-templates/templates"
    for kind in ("project", "library", "library-host"):
        folder = templates / kind
        folder.mkdir(parents=True)
        (folder / "pixi.toml").write_text('[workspace]\nname = "{{name}}"\n[environments]\nhost = ["test"]\n')
        (folder / "CMakeLists.txt").touch()
    (templates / "library/recipe").mkdir()
    (templates / "library/recipe/recipe.yaml").write_text("@PLATFORM_PACKAGE@")
    prefix = tmp_path / "prefix"
    starter = prefix / "share/rz-pros/templates/library/src"
    starter.mkdir(parents=True)
    (starter / "{{name}}.cpp").write_text("// {{package}}")
    (starter / "asset.bin").write_bytes(b"\0{{name}}")
    calls = SimpleNamespace(execs=[], pixi=[], templates=templates)

    def pixi_exec(arguments):
        calls.execs.append(arguments)
        return subprocess.CompletedProcess(arguments, 0, stdout=str(base).encode())

    def pixi(root, command, *arguments, capture_output=False):
        calls.pixi.append([command, *arguments])
        if capture_output:
            return subprocess.CompletedProcess([], 0, stdout=str(prefix).encode())
        return subprocess.CompletedProcess([], 0)

    monkeypatch.setattr(project, "pixi_exec", pixi_exec)
    monkeypatch.setattr(project, "pixi", pixi)
    return calls
