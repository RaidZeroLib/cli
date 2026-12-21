import pytest

from pixi_v5.cli import main


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    (tmp_path / "pixi.toml").write_text("""
[environments]
pros = ["v5"]
[tool.v5.program.robot]
environment = "pros"
target = "competition"
""")
    (tmp_path / "CMakeLists.txt").touch()
    monkeypatch.chdir(tmp_path)


def test_build_uses_selected_environment_and_target(workspace, pixi):
    assert main(["build", "robot"]) == 0
    assert pixi.commands == [["run", "-e", "pros", "v5-cmake", "build", "competition"]]


def test_unknown_program_lists_keys(workspace, pixi, capsys):
    assert main(["build", "typo"]) == 1
    assert capsys.readouterr().err == "pixi v5: unknown program 'typo'. Available programs: robot\n"
    assert pixi.commands == []


def test_build_forwards_definitions_in_order(workspace, pixi):
    definitions = ["-Duser label=ok", "-DLABEL=old", "-DLABEL:STRING=Practice bot;heat=2"]
    assert main(["build", "robot", *definitions]) == 0
    assert pixi.commands == [
        ["run", "-e", "pros", "v5-cmake", "build", "competition", *definitions],
    ]
