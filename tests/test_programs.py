import json

from pixi_v5.cli import main


def test_programs_lists_resolved_settings_without_building(manifest, capsys, pixi):
    with manifest.open("a") as stream:
        stream.write("""
[tool.v5.program.practice]
environment = "pros"
target = "robot"
slot = 2
icon = "x"
after = "run"
mode = "direct"
""")
    assert main(["programs"]) == 0
    assert [line.split() for line in capsys.readouterr().out.splitlines()] == [
        ["Program", "Environment", "Target", "Slot", "After"],
        ["robot", "pros", "robot", "1", "screen"],
        ["practice", "pros", "robot", "2", "run"],
    ]

    assert main(["programs", "--json"]) == 0
    robot, practice = json.loads(capsys.readouterr().out)
    assert robot == {
        "program": "robot", "environment": "pros", "target": "robot",
        "bin": "build/pros/programs/robot.bin", "elf": "build/pros/programs/robot.elf",
        "slot": 1, "name": "robot", "description": "", "icon": "robot", "after": "screen", "mode": "auto",
    }
    assert practice == dict(robot, program="practice", name="practice", slot=2, icon="x", after="run", mode="direct")
    assert not pixi.commands


def test_programs_without_registrations(manifest, capsys):
    manifest.write_text("")
    assert main(["programs", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == []
