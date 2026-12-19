# pixi v5

Create, build, and upload VEX V5 robot programs with [Pixi](https://pixi.sh).

## Create a PROS project

```sh
pixi v5 new project my-robot
cd my-robot
pixi v5 build robot
```

`pixi v5 new` installs the project's packages.
`pixi v5 build robot` looks up the program in `[tool.v5.program.robot]` and builds in its Pixi environment.
The PROS template writes its ELF and BIN to `build/pros/programs/`. Run `pixi run -e host test` for host tests.

Pass repeatable CMake cache definitions with `pixi v5 build robot -DRZ_LOGGING=ON '-DRZ_LABEL:STRING=Practice bot'`.
Definitions persist between builds in the selected environment. Pass a new value to change a setting, or use a fresh build tree to reset the cache.

## Create a library

| Command | Template | Use for |
| --- | --- | --- |
| `pixi v5 new library my-lib --platform pros` | `rz-pros` | Libraries that use PROS |
| `pixi v5 new library my-lib` | `v5-templates` | Platform-independent libraries |

Run `pixi run -e host test` in either library template. Platform libraries test portable code on your computer and build the example with the V5 toolchain.

## Development

From the CLI repository, run the following commands.

```sh
pixi run test     # Run unit tests
pixi run build    # Build pixi-v5 in output/ and test each template from the channel
```

### Platform templates

For a robot project or a platform library, the CLI combines the shared base from `v5-templates` with starter files
from the installed platform at `share/<package>/templates/<kind>/`. Build a generated platform library's example with
`pixi v5 build example`. Starter files may add to shared directories.
Paths and text can use `{{name}}` for the project name and `{{package}}` for its lowercase form.

Use `--platform`, `--toolchain`, and repeatable `--channel` options to select packages and channels.
For platform libraries, `--toolchain` selects the development compiler for the example.
Both library recipes default to `v5-gcc` for V5 verification. Set `V5_TOOLCHAIN` before running
`rattler-build build` to check another compatible compiler in a separate CI job. Platform libraries
also use that compiler to configure packaging. Consumers compile the sources with their project's toolchain
subject to the platform's compatibility requirements.
