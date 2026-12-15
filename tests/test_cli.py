import pytest

from pixi_v5 import __version__
from pixi_v5.cli import main


def test_version(capsys):
    with pytest.raises(SystemExit) as exit:
        main(["--version"])
    assert exit.value.code == 0
    assert capsys.readouterr().out == f"pixi-v5 {__version__}\n"


def test_needs_a_command(capsys):
    with pytest.raises(SystemExit) as exit:
        main([])
    assert exit.value.code == 2
    assert "required: command" in capsys.readouterr().err
