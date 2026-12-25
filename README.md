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

```sh
pixi v5 debug my-robot
```

Connect one Brain directly over USB and start a PROS program that calls `v5gdb::install()`.
The program's Pixi environment needs `v5gdb`. Attaching pauses the running program.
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

## Open the dashboard

```sh
pixi v5 dashboard
pixi v5 dashboard --device /dev/ttyACM0 --output robot.txt --log session.log
```

Press `/` for local commands. Use the arrows to select, Tab to complete and Enter to choose.
Click the input bar or press Enter to type a USB serial message. Everything in that bar, including a leading
slash, goes to the Brain as a UTF-8 line when you press Enter. The input stays open for the next line.
Press Escape to discard the unsent line and leave input.
Scroll up to review earlier output. Click **↓ Jump to latest** or press Space to follow new messages again.
Drag to select output and press Ctrl+C to copy. Use the left and right arrows to read long lines.
If copying fails, use `--no-mouse` to select and copy with your terminal. Use the keyboard for navigation.

Press `R` or enter `/run` to list installed programs. Press `U` or enter `/upload` to list project programs.
In Run, Enter, a click or a slot number starts the selected program immediately. Escape cancels. `X` stops the program.
If the dashboard controls the field, it disables the robot before switching programs. Press `A` or `D` to enable it again.
Confirm uploads with `Y`. On a build failure, press `U` to retry or Escape to return to the log.

With a controller connected over USB and a user program running, press `A` for autonomous, `S` to disable
or `D` for driver control. The same actions are available under `/fc`. Enabling can move the robot immediately.
Opening or quitting the dashboard leaves the program running. Use `/fc release` to release control without
quitting or to clear an override left by an earlier session. **Releasing can immediately start or restart driver
control.** Press `Q` to quit and automatically release active field control.

Release control or stop the program before reconnecting or uploading. The dashboard
releases control when it detects a program stop. If the connection drops, the override may persist across
program restarts. Check the controller before running again.

Use `/raw` to toggle hex and ASCII beside decoded output, or start with `--raw`. Tab switches focus.
Opening the panel shows recent bytes received and sent while it was hidden. `/clear` clears both views.
Sent lines appear in magenta with `›` beside their UTF-8 bytes, including the newline.
Scrolling either panel follows the same serial events in the other. Space returns both to live output.
On narrow screens, the raw panel temporarily hides run history. Controller serial is read-only.

Use `--headless` for streaming output. Redirecting stdout also selects this mode. Add `--raw` for unmodified bytes.

- `--output` appends only received program data. Start with `--raw` to capture the original bytes.
- `--log` appends a timestamped session with decoded PROS messages, sent lines, mode changes,
  connections and upload events. Compiler diagnostics stay on the upload screen.

Use either flag or both. Changing the view with `/raw` leaves both file formats unchanged.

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
