import pytest

from pixi_v5 import template


def test_render_template(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "{{name}}").mkdir()
    (source / "empty").mkdir()
    script = source / "{{name}}/{{package}}.sh"
    script.write_text("echo {{name}}")
    script.chmod(0o755)
    (source / ".hidden").write_bytes(b"\0{{name}}")
    root = tmp_path / "robot"
    template.render_files(source, root, {"name": "MyBot", "package": "mybot"})
    assert (root / "empty").is_dir()
    assert (root / ".hidden").read_bytes() == b"\0{{name}}"
    assert (root / "MyBot/mybot.sh").read_text() == "echo MyBot"
    assert (root / "MyBot/mybot.sh").stat().st_mode & 0o100


def test_missing_template(tmp_path):
    with pytest.raises(ValueError, match="no installed project template"):
        template.locate(tmp_path, "v5-templates", "project")
