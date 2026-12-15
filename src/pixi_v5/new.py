import argparse
import re
import shutil
import tempfile
from pathlib import Path

from pixi_v5 import build

# Where the packages with the templates, and everything they need, come from
CHANNELS = ["https://prefix.dev/ryan4253/raidzerolib", "https://prefix.dev/conda-forge"]
# The package with each kind's template, for each platform: None is a library that uses no platform. A package ships
# its templates in share/<package>/templates/<kind>.
PACKAGES = {
    ("project", "pros"): "rz-pros",
    ("library", "pros"): "rz-pros",
    ("library", None): "v5-cmake",
}


def add_parser(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser("new", help="create a robot project or a library")
    kinds = parser.add_subparsers(dest="kind", required=True, metavar="{project,library}")
    project = kinds.add_parser("project", help="a robot project, for a platform such as PROS")
    library = kinds.add_parser(
        "library", help="a library for robot projects: for a platform such as PROS, or with none, for any platform",
    )
    for kind in (project, library):
        kind.add_argument("path", type=Path, help="folder to create; its name becomes the name of what's in it")
        kind.add_argument("--pros", action="store_true", help="for PROS")
        kind.add_argument(
            "--channel", help="a channel to use packages from first, such as a folder of packages from a pull request",
        )
    parser.set_defaults(run=run)


def run(args: argparse.Namespace) -> int:
    platform = "pros" if args.pros else None
    if (args.kind, platform) not in PACKAGES:
        raise SystemExit(f"pixi v5 new: a {args.kind} needs a platform: use --pros")

    name = args.path.resolve().name
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", name):
        raise SystemExit(f"pixi v5 new: '{name}' is not a valid name: use letters, digits, '-' and '_'")
    if args.path.exists() and any(args.path.iterdir()):
        raise SystemExit(f"pixi v5 new: {args.path} is not empty")

    package = PACKAGES[args.kind, platform]
    channels = [args.channel, *CHANNELS] if args.channel else CHANNELS
    with tempfile.TemporaryDirectory() as folder:
        template = fetch_template(package, args.kind, channels, Path(folder))
        copy_template(template, args.path, {"name": name, "package": name.lower()})

    if args.channel:
        add_channel(args.path, args.channel)
    if build.pixi(args.path, "install").returncode != 0:
        raise SystemExit(f"pixi v5 new: created {args.path}, but couldn't install its packages, see above")
    next_step = "pixi v5 build" if build.has_task(args.path, "build") else "pixi run test"
    print(f"Created {name} in {args.path}. Next:\n\n    cd {args.path}\n    {next_step}")
    return 0


def fetch_template(package: str, kind: str, channels: list[str], destination: Path) -> Path:
    """Copies the templates of the package's newest build into destination, and returns the one asked for."""
    arguments = [argument for channel in channels for argument in ("--channel", channel)]
    # pixi exec keeps the environments it makes: reinstall, so that a new build of the package is used
    copied = build.pixi_exec([
        *arguments, "--force-reinstall", "--spec", package, "--",
        "sh", "-c", 'cp -R "$CONDA_PREFIX/share/$0/templates/." "$1"', package, str(destination),
    ])
    if copied.returncode != 0:
        raise SystemExit(f"pixi v5 new: couldn't get {package}'s templates, see above")
    template = destination / kind
    if not template.is_dir():
        raise SystemExit(f"pixi v5 new: {package} has no {kind} template")
    return template


def copy_template(template: Path, destination: Path, values: dict[str, str]) -> None:
    """Copies the template, with each {{key}} replaced by its value, in files and in the names of files and folders."""
    for source in sorted(template.rglob("*")):
        target = destination / fill(str(source.relative_to(template)), values)
        if source.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            target.write_text(fill(source.read_text(), values))
        except UnicodeDecodeError:
            shutil.copyfile(source, target)


def add_channel(root: Path, channel: str) -> None:
    if build.pixi(root, "workspace", "channel", "add", "--prepend", "--no-install", channel).returncode != 0:
        raise SystemExit(f"pixi v5 new: created {root}, but couldn't add {channel} to its channels, see above")


def fill(text: str, values: dict[str, str]) -> str:
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", value)
    return text
