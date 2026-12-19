import json

from pixi_v5 import project


def presets(tmp_path, *configure):
    (tmp_path / "CMakePresets.json").write_text(json.dumps({"version": 6, "configurePresets": list(configure)}))


def test_without_presets(tmp_path):
    assert project.build_folder(tmp_path) == tmp_path / "build"


def test_template_preset(tmp_path):
    presets(tmp_path, {"name": "v5", "binaryDir": "${sourceDir}/build"})
    assert project.build_folder(tmp_path) == tmp_path / "build"


def test_folder_per_preset(tmp_path):
    presets(tmp_path, {"name": "test", "binaryDir": "${sourceDir}/build/test"},
            {"name": "v5", "binaryDir": "${sourceDir}/build/${presetName}"})
    assert project.build_folder(tmp_path) == tmp_path / "build" / "v5"


def test_relative_folder(tmp_path):
    presets(tmp_path, {"name": "v5", "binaryDir": "out"})
    assert project.build_folder(tmp_path) == tmp_path / "out"


def test_inherited_folder(tmp_path):
    presets(tmp_path, {"name": "base", "hidden": True, "binaryDir": "${sourceDir}/build/${presetName}"},
            {"name": "v5", "inherits": "base"})
    assert project.build_folder(tmp_path) == tmp_path / "build" / "v5"
