import shutil

import pytest

from pixi_v5 import new
from pixi_v5.cli import main


def files(folder):
    return sorted(str(path.relative_to(folder)) for path in folder.rglob("*") if path.is_file())


def test_creates_project(tmp_path, platform, capsys):
    project = tmp_path / "my-robot"
    assert main(["new", "project", str(project), "--pros"]) == 0

    assert platform.fetched == [("rz-pros", "project", new.CHANNELS)]
    assert files(project) == [".gitignore", "CMakeLists.txt", "pixi.toml", "src/main.cpp"]
    assert (project / "src/main.cpp").read_text() == "// Hello from my-robot\n"
    assert 'name = "my-robot"' in (project / "pixi.toml").read_text()
    assert platform.pixi == [["install"]]
    assert capsys.readouterr().out.endswith("pixi v5 build\n")


def test_creates_pros_library(tmp_path, platform):
    library = tmp_path / "Timer"
    assert main(["new", "library", str(library), "--pros"]) == 0

    assert platform.fetched == [("rz-pros", "library", new.CHANNELS)]
    assert files(library) == ["include/Timer/Timer.hpp", "pixi.toml", "recipe/recipe.yaml"]
    assert (library / "recipe/recipe.yaml").read_text() == "name: timer\n"


def test_creates_library_without_platform(tmp_path, platform, capsys):
    library = tmp_path / "Units"
    assert main(["new", "library", str(library)]) == 0

    assert platform.fetched == [("v5-cmake", "library", new.CHANNELS)]
    assert files(library) == ["include/Units/Units.hpp", "pixi.toml"]
    assert capsys.readouterr().out.endswith("pixi run test\n")


def test_project_needs_platform(tmp_path, platform):
    with pytest.raises(SystemExit, match="a project needs a platform: use --pros"):
        main(["new", "project", str(tmp_path / "robot")])
    assert platform.fetched == []


def test_needs_kind(tmp_path, capsys):
    with pytest.raises(SystemExit):
        main(["new", str(tmp_path / "robot"), "--pros"])
    assert "invalid choice" in capsys.readouterr().err


def test_channel_comes_first(tmp_path, platform):
    assert main(["new", "project", str(tmp_path / "robot"), "--pros", "--channel", "file:///packages"]) == 0

    assert platform.fetched[0][2] == ["file:///packages", *new.CHANNELS]
    assert platform.pixi == [
        ["workspace", "channel", "add", "--prepend", "--no-install", "file:///packages"], ["install"],
    ]


def test_package_without_template(tmp_path, platform):
    shutil.rmtree(platform.packages / "rz-pros" / "library")
    with pytest.raises(SystemExit, match="rz-pros has no library template"):
        main(["new", "library", str(tmp_path / "Timer"), "--pros"])
    assert not (tmp_path / "Timer").exists()


def test_relative_path(tmp_path, platform, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["new", "project", "robot", "--pros"]) == 0
    assert (tmp_path / "robot" / "src" / "main.cpp").exists()


def test_into_empty_folder(tmp_path, platform):
    (tmp_path / "robot").mkdir()
    assert main(["new", "project", str(tmp_path / "robot"), "--pros"]) == 0
    assert (tmp_path / "robot" / "pixi.toml").exists()


def test_copies_files_that_are_not_text(tmp_path):
    template = tmp_path / "template"
    template.mkdir()
    (template / "logo.bmp").write_bytes(b"\xff\xfe{{name}}")
    new.copy_template(template, tmp_path / "robot", {"name": "robot"})
    assert (tmp_path / "robot" / "logo.bmp").read_bytes() == b"\xff\xfe{{name}}"


def test_rejects_invalid_name(tmp_path):
    with pytest.raises(SystemExit, match="not a valid name"):
        main(["new", "project", str(tmp_path / "my robot"), "--pros"])


def test_rejects_non_empty_folder(tmp_path):
    (tmp_path / "robot").mkdir()
    (tmp_path / "robot" / "notes.txt").write_text("")
    with pytest.raises(SystemExit, match="is not empty"):
        main(["new", "project", str(tmp_path / "robot"), "--pros"])
