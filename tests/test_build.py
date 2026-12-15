import json

import pytest

from pixi_v5 import build
from pixi_v5.cli import main


def presets(tmp_path, *configure):
    (tmp_path / "CMakePresets.json").write_text(json.dumps({"version": 6, "configurePresets": list(configure)}))


def test_without_presets(tmp_path):
    assert build.build_folder(tmp_path) == tmp_path / "build"


def test_template_preset(tmp_path):
    presets(tmp_path, {"name": "v5", "binaryDir": "${sourceDir}/build"})
    assert build.build_folder(tmp_path) == tmp_path / "build"


def test_folder_per_preset(tmp_path):
    presets(tmp_path, {"name": "test", "binaryDir": "${sourceDir}/build/test"},
            {"name": "v5", "binaryDir": "${sourceDir}/build/${presetName}"})
    assert build.build_folder(tmp_path) == tmp_path / "build" / "v5"


def test_relative_folder(tmp_path):
    presets(tmp_path, {"name": "v5", "binaryDir": "out"})
    assert build.build_folder(tmp_path) == tmp_path / "out"


def test_inherited_folder(tmp_path):
    presets(tmp_path, {"name": "base", "hidden": True, "binaryDir": "${sourceDir}/build/${presetName}"},
            {"name": "v5", "inherits": "base"})
    assert build.build_folder(tmp_path) == tmp_path / "build" / "v5"


def project(tmp_path, monkeypatch, manifest):
    (tmp_path / "pixi.toml").write_text(manifest)
    (tmp_path / "CMakeLists.txt").write_text("")
    (tmp_path / "src").mkdir()
    monkeypatch.chdir(tmp_path / "src")


def test_build_runs_build_task(tmp_path, monkeypatch, platform):
    project(tmp_path, monkeypatch, '[tasks]\nbuild = "cmake"\n')
    assert main(["build"]) == 0
    assert platform.pixi == [["run", "build"]]


def test_build_task_in_feature(tmp_path, monkeypatch, platform):
    project(tmp_path, monkeypatch, '[feature.pros.tasks.build]\ncmd = "cmake"\n')
    assert main(["build"]) == 0


def test_without_build_task(tmp_path, monkeypatch, platform):
    project(tmp_path, monkeypatch, '[tasks]\ntest = "cmake"\n')
    with pytest.raises(SystemExit, match="no build task"):
        main(["build"])
    assert platform.pixi == []
