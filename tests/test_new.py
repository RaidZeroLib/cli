import tomllib

import pytest

from pixi_v5 import new
from pixi_v5.cli import main


def files(folder):
    return sorted(str(path.relative_to(folder)) for path in folder.rglob("*") if path.is_file())


def test_project_defaults_to_pros(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(new, "create_project", lambda args, name, channels: calls.append((args, name, channels)))
    assert main(["new", "project", str(tmp_path / "my-robot")]) == 0
    args, name, channels = calls[0]
    assert (args.platform, args.toolchain, name, channels) == ("pros", "v5-gcc", "my-robot", new.CHANNELS)


def test_project_accepts_an_independent_platform_and_channel(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(new, "create_project", lambda args, name, channels: calls.append((args, channels)))
    assert main(["new", "project", str(tmp_path / "robot"), "-p", "myrt", "-t", "my-compiler", "-c", "file:///packages"]) == 0
    args, channels = calls[0]
    assert (args.platform, args.toolchain) == ("myrt", "my-compiler")
    assert channels == ["file:///packages", *new.CHANNELS]


def test_creates_pros_library(tmp_path, platform):
    library = tmp_path / "Timer"
    assert main(["new", "library", str(library), "--pros"]) == 0

    assert (library / "src/Timer.cpp").read_text() == "// timer"
    assert (library / "src/asset.bin").read_bytes() == b"\0{{name}}"
    manifest = tomllib.loads((library / "pixi.toml").read_text())
    assert manifest["environments"]["host"] == ["test"]
    assert manifest["environments"]["pros"]["features"] == ["v5", "pros", "gcc"]
    assert manifest["tool"]["v5"]["program"]["example"]["environment"] == "pros"
    assert "rz-pros ~=4.2.3" == (library / "recipe/recipe.yaml").read_text()
    assert platform.pixi[-1] == ["run", "-e", "pros", "v5-cmake", "configure", "--mode", "v5"]


def test_library_toolchain_only_changes_development_environment(tmp_path, platform):
    root = tmp_path / "Timer"
    assert main(["new", "library", str(root), "--pros", "--toolchain", "v5-custom"]) == 0
    manifest = tomllib.loads((root / "pixi.toml").read_text())
    assert manifest["feature"]["custom"]["dependencies"] == {"v5-custom": "*"}
    assert (root / "recipe/recipe.yaml").read_text() == "rz-pros ~=4.2.3"


def test_creates_library_without_platform(tmp_path, platform, capsys):
    library = tmp_path / "Units"
    assert main(["new", "library", str(library)]) == 0

    assert tomllib.loads((library / "pixi.toml").read_text())["workspace"]["name"] == "Units"
    assert capsys.readouterr().out.endswith("pixi run -e host test there.\n")
    assert platform.pixi[-1] == ["run", "-e", "host", "v5-cmake", "configure", "--mode", "host"]


def test_needs_kind(tmp_path, capsys):
    with pytest.raises(SystemExit):
        main(["new", str(tmp_path / "robot"), "--pros"])
    assert "invalid choice" in capsys.readouterr().err


def test_channels_come_first_and_are_added_before_solving(tmp_path, platform):
    channels = ["file:///packages", "file:///dependencies"]
    assert main(["new", "library", str(tmp_path / "robot"), "--pros", "-c", channels[0], "-c", channels[1]]) == 0

    args = platform.execs[0]
    assert args[:args.index("--")] == [
        *(arg for channel in [*channels, *new.CHANNELS] for arg in ("--channel", channel)),
        "--force-reinstall", "--spec", new.TEMPLATES_SPEC,
    ]
    assert platform.pixi == [
        ["workspace", "channel", "prepend", "--no-install", "--", *channels],
        ["install", "-e", "pros"],
        ["run", "-e", "pros", "python", "-c", "import os; print(os.environ['CONDA_PREFIX'])"],
        ["run", "-e", "pros", "v5-cmake", "configure", "--mode", "v5"],
    ]


def test_relative_path(tmp_path, platform, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["new", "library", "robot", "--pros"]) == 0
    assert (tmp_path / "robot" / "pixi.toml").exists()


def test_into_empty_folder(tmp_path, platform):
    (tmp_path / "robot").mkdir()
    assert main(["new", "library", str(tmp_path / "robot"), "--pros"]) == 0
    assert (tmp_path / "robot" / "pixi.toml").exists()


def test_render_template(tmp_path, platform):
    source = platform.templates / "project"
    (source / "{{name}}").mkdir()
    (source / "empty").mkdir()
    script = source / "{{name}}/{{package}}.sh"
    script.write_text("echo {{name}}")
    script.chmod(0o755)
    (source / ".hidden").write_bytes(b"\0{{name}}")
    root = tmp_path / "robot"
    new.create_base("project", new.CHANNELS, root, "MyBot")
    assert (root / "empty").is_dir()
    assert (root / ".hidden").read_bytes() == b"\0{{name}}"
    assert (root / "MyBot/mybot.sh").read_text() == "echo MyBot"
    assert (root / "MyBot/mybot.sh").stat().st_mode & 0o100


def test_create_without_template(tmp_path, platform):
    with pytest.raises(SystemExit, match="missing unknown template"):
        new.create_base("unknown", new.CHANNELS, tmp_path / "robot", "Robot")


def test_rejects_invalid_name(tmp_path):
    with pytest.raises(SystemExit, match="not a valid name"):
        main(["new", "project", str(tmp_path / "my robot"), "--pros"])


def test_rejects_non_empty_folder(tmp_path):
    (tmp_path / "robot").mkdir()
    (tmp_path / "robot" / "notes.txt").write_text("")
    with pytest.raises(SystemExit, match="is not empty"):
        main(["new", "project", str(tmp_path / "robot"), "--pros"])


def test_missing_installed_library_starter(tmp_path, platform):
    with pytest.raises(SystemExit, match="no installed library starter"):
        main(["new", "library", str(tmp_path / "Timer"), "-p", "other-provider"])
