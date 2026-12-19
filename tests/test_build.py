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
    artifacts = tmp_path / "build/pros/programs"
    artifacts.mkdir(parents=True)
    monkeypatch.chdir(artifacts)
    return artifacts


def test_build_uses_selected_environment_and_target(workspace, platform):
    for suffix in ("elf", "bin"):
        (workspace / f"competition.{suffix}").write_bytes(b"artifact")
    assert main(["build", "robot"]) == 0
    assert platform.pixi == [["run", "-e", "pros", "v5-build", "--target", "v5-bin-competition"]]


def test_build_requires_artifacts(workspace, platform):
    with pytest.raises(SystemExit, match="expected artifact"):
        main(["build", "robot"])


def test_unknown_program_lists_keys(workspace, platform):
    with pytest.raises(SystemExit, match="Available programs: robot"):
        main(["build", "typo"])
    assert platform.pixi == []


def test_build_forwards_definitions_in_order(workspace, platform):
    for suffix in ("elf", "bin"):
        (workspace / f"competition.{suffix}").write_bytes(b"artifact")
    definitions = ["-Duser label=ok", "-DLABEL=old", "-DLABEL:STRING=Practice bot;heat=2"]
    assert main(["build", "robot", *definitions]) == 0
    assert platform.pixi == [
        ["run", "-e", "pros", "v5-build", "--target", "v5-bin-competition", *definitions],
    ]
