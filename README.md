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
setting, or delete the project's `build` folder to reset them all:

```sh
pixi v5 clean
```

This removes V5 and host builds. Run it after updating `v5-gcc` too, since existing builds keep their old compiler flags.

## Program settings

Run `pixi v5 programs` to list registered programs, their environments, targets, slots and upload actions.
Use `pixi v5 programs --json` for an array of resolved settings and expected BIN and ELF paths relative
to the project root. Listing programs reads only `pixi.toml`. The files may not exist until you build.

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
mode = "auto"
```

The default slot is 1 (valid slots are 1–8). The icon defaults to `robot` and the description is empty.
`after` accepts `screen` (default), `run`, or `none`. Build flags and connection options stay on the command line.

## List connected devices

Run `pixi v5 devices` to list USB-connected V5 Brains and Controllers without opening their ports.
To select a device, pass its system port to upload, e.g. `pixi v5 upload my-robot --device /dev/ttyACM0`.

`pixi v5 devices --json` returns an array of objects with `type`, `system` and `user`. Controllers have no separate
user port, so `user` is `null`.

## Upload a program

```sh
pixi v5 upload my-robot
pixi v5 upload my-robot --slot 2 --after run
pixi v5 upload --file downloads/robot.bin --slot 3
```

Uploading stops the running program and replaces the selected slot. By default, the Brain shows
the program's run screen.

Uploading by name builds your program first and accepts the same `-D` options as `build`.
Use `--file` to upload an existing binary without building. It defaults to slot 1 and uses
the filename without its extension as the display name.

Override settings for one upload with `--name`, `--description`, `--icon`, `--slot`, `--after`, or `--mode`.

- `auto` (default) speeds up repeat uploads by sending only changes when possible.
- `refresh` installs a fresh copy as the starting point for future updates.
- `direct` uploads a standalone program without patching.

## Debug a running program

### Set up the debugger

v5gdb is in beta. From your project, add the beta channel:

```sh
pixi workspace channel prepend https://prefix.dev/ryan4253/raidzerolib-beta
```

In `pixi.toml`, set the glibc version that v5gdb needs (Ubuntu 22.04 or newer) and add the package:

```toml
[workspace]
platforms = [{ name = "linux-v5", subdir = "linux-64", glibc = "2.34" }]

[environments.pros.dependencies]
v5gdb = "*"
```

In `CMakeLists.txt`, find v5gdb beside `v5-platform` and link it to the program:

```cmake
find_package(v5gdb REQUIRED)
v5_program(my-robot SOURCES src PLATFORM v5::platform LIBRARIES v5gdb::v5gdb)
```

Then include `<v5gdb/v5gdb.h>` and call `v5gdb::install()` in `initialize()`.

### Attach

Connect one Brain directly over USB, start the program, then attach. This pauses the program.

```sh
pixi v5 debug my-robot
```

The command uses the existing ELF without rebuilding or uploading. Choose the program that matches
the running binary, even if you uploaded it to a different slot.

If GDB waits at `Ignoring packet error`, the running program hasn't called `v5gdb::install()`.

Motors keep running while the program is paused. To stop them at breakpoints, install the debugger with
`v5gdb::install({.stop_motors_on_break = true})`.

Options after `--` go to v5gdb, which passes `-C` options on to GDB:

```sh
pixi v5 debug my-robot -- -C=--tui
```

## Open a terminal

```sh
pixi v5 terminal
```

This prints the running program's output and sends it what you type, a line at a time. Press Ctrl+C to exit;
the program keeps running. Connect the Brain or a controller over USB, and use `--device` if several are connected.

Bytes pass through unchanged in both directions, so you can pipe them through your own tools:

```sh
pixi v5 terminal > robot.log
pixi v5 terminal | python decode.py
echo "kp 1.5" | pixi v5 terminal
```

Output continues after piped input ends.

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
`{{platform}}` (platform package and environment name), and `{{toolchain}}`.
