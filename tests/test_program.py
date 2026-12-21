import pytest

from pixi_v5.program import Program, UploadSettings
from pixi_v5.protocol import AfterUpload, Icon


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


def test_defaults_and_aliases(manifest):
    with manifest.open("a") as stream:
        stream.write("""
[tool.v5.program.practice]
environment = "pros"
target = "robot"
name = "Practice"
slot = 2
icon = "x"
description = "Testing"
after = "run"
""")
    before = manifest.read_bytes()
    robot = Program.load("robot")
    assert robot == Program(manifest.parent, "pros", "robot", UploadSettings("robot"))
    practice = Program.load("practice")
    upload = UploadSettings("Practice", 2, Icon.X, "Testing", AfterUpload.RUN)
    assert practice == Program(manifest.parent, "pros", "robot", upload)
    assert robot.binary == practice.binary == manifest.parent / "build/pros/programs/robot.bin"
    assert robot.elf == practice.elf == robot.binary.with_suffix(".elf")
    assert manifest.read_bytes() == before


@pytest.mark.parametrize("field,value", [
    ("slot", True), ("slot", 9), ("description", "two\nlines"),
    ("mode", "bad"), ("after", "bad"), ("name", 1), ("description", False), ("icon", 42),
])
def test_invalid_upload_settings(field, value):
    with pytest.raises(ValueError, match=field):
        UploadSettings.from_toml(**{"name": "MyBot", field: value})


@pytest.mark.parametrize("table, diagnostic", [
    ('[tool.v5.program.bad]\nenvironment = "../host"', "invalid environment"),
    ('[tool.v5.program.bad]\nenvironment = "pros"\ntarget = "../other"', "invalid target"),
    ('[tool.v5.program.bad]\nport = "usb"', "port"),
    ('[tool.v5.program.bad]\nroot = "/tmp"', "root"),
    ('[tool.v5.program.bad]', "missing environment"),
    ('[tool.v5.program.bad]\nenvironment = "pros"\nslot = 0', "program.bad.*slot"),
    ('[tool.v5.program]\nbad = 1', "must be a TOML table"),
    ('[tool.v5]\nprogram = []', "expected a"),
    ('[tool.v5.program.bad]\nenvironment = "pros"\nicon = "missing"', "program.bad.*unknown icon"),
    ('[tool.v5.program.bad]\nenvironment = "pros"\nafter = 1', "program.bad.*unknown after"),
    ('', "unknown program"),
])
def test_invalid_manifest(manifest, table, diagnostic):
    manifest.write_text('[environments]\npros = ["v5"]\n' + table)
    with pytest.raises(ValueError, match=diagnostic):
        Program.load("bad")
