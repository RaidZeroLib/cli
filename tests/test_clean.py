from pixi_v5.cli import main


def test_clean_deletes_only_the_build_folder(manifest):
    build = manifest.parent / "build"
    for environment in ("pros", "host"):
        (build / environment).mkdir(parents=True)
        (build / environment / "CMakeCache.txt").touch()

    # The manifest fixture runs this from the project's src folder.
    assert main(["clean"]) == 0
    assert not build.exists()
    assert manifest.is_file() and (manifest.parent / "src").is_dir()

    assert main(["clean"]) == 0


def test_clean_requires_a_project(tmp_path, monkeypatch, capsys):
    (tmp_path / "build").mkdir()
    monkeypatch.chdir(tmp_path)
    assert main(["clean"]) == 1
    assert "not inside a V5 project" in capsys.readouterr().err
    assert (tmp_path / "build").is_dir()
