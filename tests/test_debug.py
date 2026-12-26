from unittest.mock import MagicMock, Mock

import pytest

from pixi_v5 import ports
from pixi_v5.cli import main


@pytest.mark.parametrize("platform, executable", [("linux", "bin/v5gdb"), ("win32", "bin/v5gdb.exe")])
@pytest.mark.parametrize("packages", [[], ["lemlib", "pros"]])
def test_debug_attaches_with_existing_elf(manifest, pixi, monkeypatch, capsys, packages, platform, executable):
    monkeypatch.setattr("pixi_v5.debug.platform", platform)
    with manifest.open("a") as file:
        file.write('target = "competition"\n')
    elf = manifest.parent / "build/pros/programs/competition.elf"
    brain = MagicMock(wireless=False)
    monkeypatch.setattr(ports, "find_devices", lambda: [brain])
    launch = Mock(side_effect=SystemExit(0))
    monkeypatch.setattr("os.execvp", launch)

    assert main(["debug", "robot"]) == 1
    assert "missing competition.elf" in capsys.readouterr().err
    brain.connect.assert_not_called()

    elf.parent.mkdir(parents=True)
    elf.touch()
    session = brain.connect.return_value
    info = session.__aenter__.return_value.system_info.return_value
    info.current_program = 0
    assert main(["debug", "robot"]) == 1
    assert "no user program" in capsys.readouterr().err

    info.current_program = 2
    assert main(["debug", "robot"]) == 1
    assert "Add it to the pros environment" in capsys.readouterr().err
    launch.assert_not_called()

    v5gdb = pixi.project_prefix / executable
    v5gdb.parent.mkdir(parents=True)
    v5gdb.touch()
    sources = pixi.project_prefix / "share/v5-sources"
    for package in packages:
        (sources / package).mkdir(parents=True)
    if packages:
        (sources / "README").touch()

    with pytest.raises(SystemExit):
        main(["debug", "robot", "--", "--lldb", "-C=--tui"])
    launch.assert_called_once_with("pixi", [
        "pixi", "run", "--manifest-path", str(manifest), "-e", "pros",
        "v5gdb", "--user-io", "raw",
        *(f"--client-arg=--directory={sources / package}" for package in packages),
        str(elf), "--lldb", "-C=--tui",
    ])


@pytest.mark.parametrize("devices", [
    [],
    [ports.Device("controller", None)],
    [ports.Device("a", "b"), ports.Device("c", "d")],
])
def test_debug_requires_one_wired_brain(manifest, monkeypatch, capsys, devices):
    elf = manifest.parent / "build/pros/programs/robot.elf"
    elf.parent.mkdir(parents=True)
    elf.touch()
    monkeypatch.setattr(ports, "find_devices", lambda: devices)
    assert main(["debug", "robot"]) == 1
    assert "exactly one V5 Brain" in capsys.readouterr().err
