import argparse
import re
from pathlib import Path

from pixi_v5 import project, template

PLATFORM_ALIASES = {
    "pros": "rz-pros",
}


def add_parser(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser("new", help="create a robot project or a library")

    kinds = parser.add_subparsers(dest="kind", required=True)
    for kind, default in (("project", "pros"), ("library", None)):
        sub = kinds.add_parser(kind, help=f"create a {kind}")
        sub.add_argument("path", type=Path, help="folder to create, named after the project")
        sub.add_argument("-p", "--platform", default=default, help=f"default: {default or 'portable'}")
        sub.add_argument("-t", "--toolchain", default="v5-gcc")
        sub.add_argument("-c", "--channel", action="append", default=[], help="prepend a package channel (repeatable)")

    parser.set_defaults(run=run)


async def run(args: argparse.Namespace) -> int:
    root = args.path.resolve()
    if args.path.is_symlink() or (root.exists() and (not root.is_dir() or any(root.iterdir()))):
        raise ValueError(f"{args.path} is not empty")

    name = root.name
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", name):
        raise ValueError(f"'{name}' is not a valid name: use letters, digits, '-' and '_'")

    placeholders = {"name": name, "package": name.lower()}
    if args.platform is not None:
        placeholders.update(platform_placeholders(args.platform, args.toolchain))
        template_name = args.kind
        environment = args.platform
    else:
        template_name = "library-host"
        environment = "host"

    async def apply_template(prefix: Path, package: str) -> None:
        source = template.locate(prefix, package, template_name)
        template.render_files(source, root, placeholders)
        if args.channel and (source / "pixi.toml").is_file():
            await project.pixi(root, "workspace", "channel", "prepend", "--no-install", "--", *args.channel)

    temporary_prefix = await project.install_temporary_package("v5-templates", args.channel)
    await apply_template(temporary_prefix, "v5-templates")

    if args.platform:
        project_prefix = await project.get_environment_prefix(root, environment)
        await apply_template(project_prefix, placeholders["platform_package"])

    await project.pixi(root, "run", "-e", environment, "v5-cmake", "configure")

    next_command = {"project": f"v5 build {name}", "library": f"v5 build {name}-example", "library-host": "run test"}
    print(f"Created {name} in {args.path}. Run pixi {next_command[template_name]} there.")
    return 0


def platform_placeholders(platform: str, toolchain: str) -> dict[str, str]:
    package = PLATFORM_ALIASES.get(platform, platform)
    for value in (platform, toolchain):
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", value):
            raise ValueError(f"invalid package name {value!r}")

    if platform in {"host", "default"}:
        raise ValueError(f"reserved environment name {platform!r}")

    if package == toolchain:
        raise ValueError("platform and toolchain must be different packages")

    return {
        "platform": platform,
        "platform_package": package,
        "toolchain": toolchain,
    }
