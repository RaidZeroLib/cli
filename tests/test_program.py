import pytest

from pixi_v5.program import Program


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
icon = "robot"
description = "Testing"
after = "run"
""")
    before = manifest.read_bytes()
    robot = Program.load("robot")
    assert robot == Program(manifest.parent, "pros", "robot", "robot", 1, None, "", "screen")
    practice = Program.load("practice")
    assert practice == Program(manifest.parent, "pros", "robot", "Practice", 2, "robot", "Testing", "run")
    assert robot.binary == practice.binary == manifest.parent / "build/pros/programs/robot.bin"
    assert robot.elf == practice.elf == robot.binary.with_suffix(".elf")
    assert manifest.read_bytes() == before


@pytest.mark.parametrize("field,value", [
    ("slot", True), ("slot", 9), ("target", "../other"), ("environment", "../host"),
    ("after", "bad"), ("name", 1), ("description", False), ("icon", 42),
])
def test_invalid_fields(tmp_path, field, value):
    settings = dict(environment="pros", target="robot", name="MyBot")
    settings[field] = value
    with pytest.raises(ValueError, match=field):
        Program(tmp_path, **settings)


@pytest.mark.parametrize("table, diagnostic", [
    ('[tool.v5.program.bad]\nport = "usb"', "port"),
    ('[tool.v5.program.bad]\nroot = "/tmp"', "root"),
    ('[tool.v5.program.bad]', "missing environment"),
    ('[tool.v5.program.bad]\nenvironment = "pros"\nslot = 0', "program.bad.*slot"),
    ('[tool.v5.program]\nbad = 1', "must be a TOML table"),
    ('[tool.v5]\nprogram = []', "expected a"),
    ('', "unknown program"),
])
def test_invalid_manifest(manifest, table, diagnostic):
    manifest.write_text('[environments]\npros = ["v5"]\n' + table)
    with pytest.raises(ValueError, match=diagnostic):
        Program.load("bad")
