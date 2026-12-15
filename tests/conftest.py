import shutil
import subprocess
from types import SimpleNamespace

import pytest

from pixi_v5 import build, new

# Each package's templates, as share/<package>/templates holds them
TEMPLATES = {
    "rz-pros/project/pixi.toml": '[workspace]\nname = "{{name}}"\n[tasks]\nbuild = "cmake"\n',
    "rz-pros/project/CMakeLists.txt": "project({{name}} C CXX)\n",
    "rz-pros/project/.gitignore": "build/\n",
    "rz-pros/project/src/main.cpp": "// Hello from {{name}}\n",
    "rz-pros/library/pixi.toml": '[workspace]\nname = "{{name}}"\n[tasks]\nbuild = "cmake"\n',
    "rz-pros/library/recipe/recipe.yaml": "name: {{package}}\n",
    "rz-pros/library/include/{{name}}/{{name}}.hpp": "#pragma once\n",
    "v5-cmake/library/pixi.toml": '[workspace]\nname = "{{name}}"\n[tasks]\ntest = "cmake"\n',
    "v5-cmake/library/include/{{name}}/{{name}}.hpp": "#pragma once\n",
}


@pytest.fixture
def platform(tmp_path, monkeypatch):
    """Stands in for the packages' templates and for pixi, without the network. Records the templates fetched and the
    pixi commands run on the project."""
    packages = tmp_path / "packages"
    for path, text in TEMPLATES.items():
        file = packages / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)
    calls = SimpleNamespace(fetched=[], pixi=[])

    def fetch_template(package, kind, channels, destination):
        calls.fetched.append((package, kind, channels))
        shutil.copytree(packages / package, destination, dirs_exist_ok=True)
        if not (destination / kind).is_dir():
            raise SystemExit(f"pixi v5 new: {package} has no {kind} template")
        return destination / kind

    def pixi(root, command, *arguments):
        calls.pixi.append([command, *arguments])
        return subprocess.CompletedProcess([], 0)

    monkeypatch.setattr(new, "fetch_template", fetch_template)
    monkeypatch.setattr(build, "pixi", pixi)
    calls.packages = packages
    return calls
