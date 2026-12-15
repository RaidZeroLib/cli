# pixi v5

Create, build, and upload VEX V5 robot programs with [Pixi](https://pixi.sh).

## Create a PROS project

```sh
pixi v5 new project my-robot --pros
cd my-robot
pixi v5 build
```

`pixi v5 new` installs the project's packages.
`pixi v5 build` builds the program. It runs `pixi run build`.

## Create a library

| Command | Template | Use for |
| --- | --- | --- |
| `pixi v5 new library my-lib --pros` | `rz-pros` | Libraries that use PROS |
| `pixi v5 new library my-lib` | `v5-cmake` | Platform-independent libraries |

For a platform-independent library, run `pixi run test` inside the library folder to test on your computer.

## Development

From the CLI repository, run the following commands.

```sh
pixi run test     # Run unit tests
pixi run build    # Build pixi-v5 in output/ and test each template from the channel
```

### Platform templates

Platform packages such as `rz-pros` provide `project` and `library` templates under `share/<package>/templates/`.
When copying a template, `pixi v5 new` replaces `{{name}}` with the folder name and `{{package}}` with its lowercase form
in file contents, filenames, and directory names.

V5 templates need a `build` task in `pixi.toml` and a `v5` configure preset in `CMakePresets.json`.
