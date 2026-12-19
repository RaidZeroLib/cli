import argparse
import os
import re
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from pixi_v5 import project

# Where the packages with the templates, and everything they need, come from
CHANNELS = ["https://prefix.dev/ryan4253/raidzerolib", "https://prefix.dev/conda-forge"]
TEMPLATES_SPEC = "v5-templates >=0.1.2,<0.2"


def add_parser(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser("new", help="create a robot project or a library")
    kinds = parser.add_subparsers(dest="kind", required=True, metavar="{project,library}")
    project = kinds.add_parser("project", help="a robot project, for a platform such as PROS")
    library = kinds.add_parser(
        "library", help="a library for robot projects: for a platform such as PROS, or with none, for any platform",
    )
    selection = project.add_mutually_exclusive_group()
    selection.add_argument("-p", "--platform", default="pros")
    selection.add_argument("--pros", dest="platform", action="store_const", const="pros", help=argparse.SUPPRESS)
    selection = library.add_mutually_exclusive_group()
    selection.add_argument("-p", "--platform")
    selection.add_argument("--pros", dest="platform", action="store_const", const="pros", help=argparse.SUPPRESS)
    for kind in (project, library):
        kind.add_argument("-t", "--toolchain", default="v5-gcc")
        kind.add_argument("path", type=Path, help="folder to create; its name becomes the name of what's in it")
        kind.add_argument(
            "-c", "--channel", action="append", default=[], help="prepend a package channel (repeatable)",
        )
    parser.set_defaults(run=run)


def run(args: argparse.Namespace) -> int:
    name = args.path.resolve().name
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", name):
        raise SystemExit(f"pixi v5 new: '{name}' is not a valid name: use letters, digits, '-' and '_'")
    if args.path.is_symlink() or (args.path.exists() and (not args.path.is_dir() or any(args.path.iterdir()))):
        raise SystemExit(f"pixi v5 new: {args.path} is not empty")

    channels = [*args.channel, *CHANNELS]
    if args.kind == "project":
        create_project(args, name, channels)
        print(f"Created {name} in {args.path}. Run pixi v5 build robot there.")
        return 0

    if args.platform is not None:
        create_platform_project(args, name, channels, "library", "example")
        print(f"Created {name} in {args.path}. Run pixi v5 build example there.")
        return 0

    root = args.path.resolve()
    create_base("library-host", channels, root, name)
    add_channels(root, args.channel)
    if project.pixi(root, "install", "-e", "host").returncode:
        raise SystemExit(f"pixi v5 new: created {root}, but could not install environment 'host'")
    configure(root, "host", "host")
    print(f"Created {name} in {args.path}. Run pixi run -e host test there.")
    return 0

def create_project(args: argparse.Namespace, name: str, channels: list[str]) -> None:
    create_platform_project(args, name, channels, "project", "robot")


def create_platform_project(
    args: argparse.Namespace, name: str, channels: list[str], kind: str, program: str,
) -> None:
    platform = args.platform
    package = "rz-pros" if platform == "pros" else platform
    compiler = args.toolchain
    feature = compiler.removeprefix("v5-")
    for value in (platform, package, compiler, feature):
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", value):
            raise SystemExit(f"pixi v5 new: invalid package or feature name {value!r}")
    if len({platform, feature, "host", "default", "test", "v5"}) != 6 or package == compiler:
        raise SystemExit("pixi v5 new: platform and toolchain features must have distinct, nonreserved names")

    root = args.path.resolve()
    with TemporaryDirectory() as scratch:
        base = Path(scratch) / "base"
        create_base(kind, channels, base, name)
        package_spec = '{ version = "~=4.2.3", build-number = ">=9" }' if package == "rz-pros" else '"*"'
        compiler_spec = '{ version = "*", build-number = ">=4" }' if compiler == "v5-gcc" else '"*"'
        with (base / "pixi.toml").open("a") as manifest:
            manifest.write(
                f'\n[feature.{platform}.dependencies]\n{package} = {package_spec}\n'
                f'\n[feature.{feature}.dependencies]\n{compiler} = {compiler_spec}\n'
                f'\n[environments.{platform}]\nfeatures = ["v5", "{platform}", "{feature}"]\n'
                f'\n[tool.v5.program.{program}]\nenvironment = "{platform}"\n'
            )
        if kind == "library":
            recipe = base / "recipe/recipe.yaml"
            platform_requirement = f"{package} ~=4.2.3" if package == "rz-pros" else package
            recipe.write_text(recipe.read_text().replace("@PLATFORM_PACKAGE@", platform_requirement))
        # Check the destination again after rendering the base.
        root.mkdir(parents=True, exist_ok=True)
        if any(root.iterdir()):
            raise SystemExit(f"pixi v5 new: {root} is not empty")
        shutil.copytree(base, root, dirs_exist_ok=True)
        add_channels(root, args.channel)
        installed = project.pixi(root, "install", "-e", platform)
        if installed.returncode:
            raise SystemExit(f"pixi v5 new: created {root}, but could not install environment {platform!r}; see Pixi output above")
        code = "import os; print(os.environ['CONDA_PREFIX'])"
        prefix = project.pixi(root, "run", "-e", platform, "python", "-c", code, capture_output=True)
        if prefix.returncode:
            raise SystemExit(f"pixi v5 new: could not locate the installed prefix for {platform!r}")
        installed_prefix = Path(os.fsdecode(prefix.stdout).strip())
        if not installed_prefix.is_absolute():
            raise SystemExit(f"pixi v5 new: invalid installed prefix for {platform!r}: {installed_prefix}")
        source = installed_prefix / "share" / package / "templates" / kind
        if not source.is_dir():
            raise SystemExit(f"pixi v5 new: {package} has no installed {kind} starter at {source}")
        overlay = Path(scratch) / "overlay"
        render_template(source, overlay, name)
        for entry in sorted(overlay.rglob("*")):
            destination = root / entry.relative_to(overlay)
            if destination.is_symlink() or (destination.exists() and not (entry.is_dir() and destination.is_dir())):
                raise SystemExit(f"pixi v5 new: {package} template conflicts with {destination.relative_to(root)}")
        shutil.copytree(overlay, root, dirs_exist_ok=True)

    configure(root, platform, "v5")


def configure(root: Path, environment: str, mode: str) -> None:
    if project.pixi(root, "run", "-e", environment, "v5-cmake", "configure", "--mode", mode).returncode:
        raise SystemExit(f"pixi v5 new: created {root}, but initial configure failed")


def render_template(source: Path, destination: Path, name: str) -> None:
    if destination.exists() and any(destination.iterdir()):
        raise SystemExit(f"pixi v5 new: {destination} is not empty")
    destination.mkdir(parents=True, exist_ok=True)
    for entry in sorted(source.rglob("*")):
        if entry.is_symlink():
            raise SystemExit(f"pixi v5 new: template contains a symbolic link: {entry}")
        relative = str(entry.relative_to(source))
        target = destination / relative.replace("{{name}}", name).replace("{{package}}", name.lower())
        if target.exists():
            raise SystemExit(f"pixi v5 new: template paths collide at {target.relative_to(destination)}")
        if entry.is_dir():
            target.mkdir(parents=True)
            continue
        if not entry.is_file():
            raise SystemExit(f"pixi v5 new: template entry is not a regular file: {entry}")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(entry, target)
        content = target.read_bytes()
        if b"\0" in content:
            continue
        try:
            text = content.decode()
        except UnicodeDecodeError:
            continue
        target.write_bytes(text.replace("{{name}}", name).replace("{{package}}", name.lower()).encode())


def create_base(kind: str, channels: list[str], destination: Path, name: str) -> None:
    arguments = [argument for channel in channels for argument in ("--channel", channel)]
    # Use the CLI's interpreter to locate the data-only package in Pixi's temporary environment.
    result = project.pixi_exec([
        *arguments, "--force-reinstall", "--spec", TEMPLATES_SPEC, "--",
        sys.executable, "-I", "-S", "-c", "import os; print(os.environ['CONDA_PREFIX'])",
    ])
    if result.returncode:
        raise SystemExit("pixi v5 new: could not locate v5-templates")
    prefix = Path(os.fsdecode(result.stdout).strip())
    source = prefix / "share/v5-templates/templates" / kind
    if not prefix.is_absolute() or not source.is_dir():
        raise SystemExit(f"pixi v5 new: missing {kind} template at {source}")
    render_template(source, destination, name)


def add_channels(root: Path, channels: list[str]) -> None:
    if channels and project.pixi(root, "workspace", "channel", "prepend", "--no-install", "--", *channels).returncode:
        raise SystemExit(f"pixi v5 new: created {root}, but could not add its channels; see Pixi output above")
