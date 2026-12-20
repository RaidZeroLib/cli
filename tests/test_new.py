import tomllib
from unittest.mock import AsyncMock

import pytest

from pixi_v5 import project
from pixi_v5.cli import main


@pytest.fixture
def templates(pixi):
    """Create local starter files for the real template renderer."""
    templates = pixi.temporary_prefix / "share/v5-templates/templates"
    for kind in ("project", "library", "library-host"):
        folder = templates / kind
        folder.mkdir(parents=True)
        (folder / "pixi.toml").write_text('[workspace]\nname = "{{name}}"\n[environments]\nhost = ["test"]\n')
        if kind != "library-host":
            (folder / "selection.txt").write_text("{{platform}} {{platform_package}} {{toolchain}}")
        (folder / "CMakeLists.txt").touch()
    (templates / "library/recipe").mkdir()
    (templates / "library/recipe/recipe.yaml").write_text("{{platform_package}}")
    starter = pixi.project_prefix / "share/rz-pros/templates/library/src"
    starter.mkdir(parents=True)
    (starter / "{{name}}.cpp").write_text("// {{package}}")
    for package in ("rz-pros", "myrt"):
        folder = pixi.project_prefix / "share" / package / "templates/project"
        folder.mkdir(parents=True)
        (folder / "main.cpp").write_text("// {{name}}")
    return pixi.project_prefix / "share"


def test_project_defaults_to_pros(tmp_path, templates, capsys):
    root = tmp_path / "my-robot"
    assert main(["new", "project", str(root)]) == 0
    assert (root / "selection.txt").read_text() == "pros rz-pros v5-gcc"
    assert (root / "main.cpp").read_text() == "// my-robot"
    assert "pixi v5 build my-robot" in capsys.readouterr().out


def test_project_accepts_an_independent_platform(tmp_path, templates, pixi):
    root = tmp_path / "robot"
    assert main(["new", "project", str(root), "-p", "myrt", "-t", "my-compiler"]) == 0
    assert (root / "selection.txt").read_text() == "myrt myrt my-compiler"
    assert pixi.commands[-1] == ["run", "-e", "myrt", "v5-cmake", "configure"]


def test_library_toolchain_only_changes_development_environment(tmp_path, templates, pixi, capsys):
    root = tmp_path / "Timer"
    assert main(["new", "library", str(root), "--platform", "pros", "--toolchain", "v5-custom"]) == 0
    assert (root / "selection.txt").read_text() == "pros rz-pros v5-custom"
    assert (root / "recipe/recipe.yaml").read_text() == "rz-pros"
    assert (root / "src/Timer.cpp").read_text() == "// timer"
    assert "pixi v5 build Timer-example" in capsys.readouterr().out
    assert pixi.commands[-1] == ["run", "-e", "pros", "v5-cmake", "configure"]


def test_creates_library_without_platform(tmp_path, templates, pixi, capsys):
    library = tmp_path / "Units"
    assert main(["new", "library", str(library)]) == 0

    assert tomllib.loads((library / "pixi.toml").read_text())["workspace"]["name"] == "Units"
    assert capsys.readouterr().out.endswith("pixi run test there.\n")
    assert pixi.commands[-1] == ["run", "-e", "host", "v5-cmake", "configure"]


def test_channels_take_priority_before_platform_install(tmp_path, templates, pixi):
    first, second = "file:///packages", "file:///dependencies"
    assert main(["new", "project", str(tmp_path / "robot"), "-c", first, "-c", second]) == 0

    install, prepend, resolve, configure = pixi.commands
    channels = [install[i + 1] for i, arg in enumerate(install) if arg == "--channel"]
    assert channels == [first, second, *project.CHANNELS]
    assert prepend == ["workspace", "channel", "prepend", "--no-install", "--", first, second]
    assert resolve[:3] == ["run", "-e", "pros"]
    assert configure == ["run", "-e", "pros", "v5-cmake", "configure"]


def test_relative_path_to_empty_folder(tmp_path, templates, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "robot").mkdir()
    assert main(["new", "project", "robot"]) == 0
    assert (tmp_path / "robot/main.cpp").read_text() == "// robot"


def test_pixi_failure_stops_creation(tmp_path, monkeypatch):
    process = AsyncMock(returncode=7)
    process.communicate.return_value = (b"", None)
    monkeypatch.setattr(project.asyncio, "create_subprocess_exec", AsyncMock(return_value=process))
    root = tmp_path / "robot"
    assert main(["new", "project", str(root)]) == 7
    assert not root.exists()


def test_rejects_invalid_name(tmp_path, capsys):
    assert main(["new", "project", str(tmp_path / "my robot"), "--platform", "pros"]) == 1
    assert "not a valid name" in capsys.readouterr().err


def test_rejects_non_empty_folder(tmp_path, capsys):
    (tmp_path / "robot").mkdir()
    (tmp_path / "robot" / "notes.txt").write_text("")
    assert main(["new", "project", str(tmp_path / "robot"), "--platform", "pros"]) == 1
    assert "is not empty" in capsys.readouterr().err


def test_missing_installed_library_starter(tmp_path, templates, capsys):
    assert main(["new", "library", str(tmp_path / "Timer"), "-p", "other-provider"]) == 1
    assert "no installed library template" in capsys.readouterr().err


def test_starter_replaces_shared_files_and_keeps_custom_channels(tmp_path, templates, pixi):
    starter = templates / "rz-pros/templates/project"
    (starter / "pixi.toml").write_text('[workspace]\nname = "{{name}}-custom"\n')
    (starter / "CMakeLists.txt").write_text("project({{name}})")
    root = tmp_path / "robot"
    assert main(["new", "project", str(root), "-c", "file:///packages"]) == 0
    assert (root / "CMakeLists.txt").read_text() == "project(robot)"
    assert (root / "main.cpp").read_text() == "// robot"
    assert tomllib.loads((root / "pixi.toml").read_text()) == {"workspace": {"name": "robot-custom"}}
    prepend = ["workspace", "channel", "prepend", "--no-install", "--", "file:///packages"]
    assert pixi.commands.count(prepend) == 2
    assert pixi.commands[-2:] == [prepend, ["run", "-e", "pros", "v5-cmake", "configure"]]
