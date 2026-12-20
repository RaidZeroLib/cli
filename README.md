# pixi v5

Create, build, and upload VEX V5 robot programs with [Pixi](https://pixi.sh).

## Create a project

```sh
pixi v5 new project my-robot
cd my-robot
pixi v5 build my-robot
```

`pixi v5 new` installs dependencies and configures the project. By default, the program takes the
project folder's name. `pixi v5 build my-robot` reads `[tool.v5.program.my-robot]` from `pixi.toml`
and builds in the selected environment. Find the ELF and BIN files in `build/<environment>/programs/`.

Run `pixi run test` for host tests.

Use `--platform` and `--toolchain` to choose the platform and compiler. This command makes the defaults
explicit and creates the same project as the first example.

```sh
pixi v5 new project my-robot --platform pros --toolchain v5-gcc
```

Use `--channel` to prepend a package channel. You can repeat it to add multiple channels.

## Build options

Pass CMake cache definitions with `-D`. For example, to set two options in one build, run

```sh
pixi v5 build my-robot -DRZ_LOGGING=ON '-DRZ_LABEL:STRING=Practice bot'
```

CMake remembers these settings for later builds in the same environment. Pass a new value to change a
setting or start with a fresh build directory to reset the cache.

## Program settings

Each `[tool.v5.program.<key>]` table in `pixi.toml` selects a Pixi environment and stores the program's defaults.
Only `environment` is required. The CMake target and display name both default to the program key.
Two keys can select the same build with different device settings.

```toml
[tool.v5.program.practice]
environment = "pros"
target = "my-robot"
name = "Practice"
slot = 2
icon = "robot"
description = "Practice configuration"
after = "run"
```

The default slot is 1 (valid slots are 1–8). The icon is unset and the description is empty by default.
`after` accepts `screen` (default), `run`, or `none`. Build flags and connection options stay on the command line.

## Upload a program

```sh
pixi v5 upload my-robot
pixi v5 upload my-robot --slot 2 --after run
pixi v5 upload --file downloads/robot.bin --slot 3
```

Uploading stops the running program and replaces the selected slot. By default, the brain shows
the program's run screen. Use `--port` to select a connected brain or controller when several are present.

A named upload builds the registered target first and accepts the same `-D` options as `build`.
Use `--name`, `--description`, `--icon`, `--slot`, or `--after` to override settings for one upload.
The default icon is `robot`. With `--file`, the CLI skips project lookup and compilation, uses the
filename stem as the display name, and defaults to slot 1.

## Create a library

| Command | Creates |
| --- | --- |
| `pixi v5 new library Timer` | A portable library |
| `pixi v5 new library Timer --platform pros` | A platform library with a robot example |

Run `pixi run test` from either library's directory. For a platform library, build the example with
`pixi v5 build Timer-example`. The `--toolchain` option selects the example's compiler. Consumers
compile the library with their own project's toolchain.

## Development

From the CLI repository, run the following commands.

```sh
pixi run test     # Run unit tests
pixi run build    # Build pixi-v5 in output/ and test each template from the channel
```

### Providing platform templates

Install starter files under `share/<package>/templates/project/` or `share/<package>/templates/library/`.
The CLI renders `v5-templates` first, then applies the platform files. A matching path replaces the
shared file in full, including `pixi.toml`. If you replace the manifest, keep the selected environment
so the CLI can configure it.

Paths and text files support `{{name}}` (project name), `{{package}}` (lowercase project name),
`{{platform}}`, `{{platform_package}}`, and `{{toolchain}}`.
