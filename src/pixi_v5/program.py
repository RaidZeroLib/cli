import re
import tomllib
from dataclasses import dataclass, fields
from enum import StrEnum, auto
from pathlib import Path
from typing import Self

from . import project
from .protocol import AfterUpload, Icon


class UploadMode(StrEnum):
    AUTO = auto()
    DIRECT = auto()
    REFRESH = auto()


@dataclass(frozen=True)
class UploadSettings:
    """Upload settings shared by registered programs and standalone binaries."""

    name: str
    slot: int = 1
    icon: Icon = Icon.ROBOT
    description: str = ""
    after: AfterUpload = AfterUpload.SCREEN
    mode: UploadMode = UploadMode.AUTO

    @classmethod
    def from_toml(cls, **settings) -> Self:
        if "icon" in settings:
            settings["icon"] = Icon.parse(settings["icon"])
        if "after" in settings:
            settings["after"] = AfterUpload.parse(settings["after"])
        if "mode" in settings:
            try:
                settings["mode"] = UploadMode(settings["mode"])
            except ValueError:
                raise ValueError(f"unknown mode {settings['mode']!r}. Choose from {', '.join(UploadMode)}") from None
        return cls(**settings)

    def __post_init__(self) -> None:
        if type(self.slot) is not int or not 1 <= self.slot <= 8:
            raise ValueError("slot must be an integer from 1 to 8")
        if not isinstance(self.name, str) or not isinstance(self.description, str):
            raise ValueError("name and description must be strings")
        if any(char in self.name + self.description for char in "\r\n\0"):
            raise ValueError("program name and description must be single lines without null bytes")


@dataclass(frozen=True)
class Program:
    """A resolved [tool.v5.program.<key>] entry, shared by build and device commands."""

    root: Path
    environment: str
    target: str
    upload: UploadSettings

    def __post_init__(self) -> None:
        if not isinstance(self.environment, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]*", self.environment):
            raise ValueError(f"invalid environment {self.environment!r}")
        if not isinstance(self.target, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.+-]*", self.target):
            raise ValueError(f"invalid target {self.target!r}")

    @property
    def binary(self) -> Path:
        return self.root / "build" / self.environment / "programs" / f"{self.target}.bin"

    @property
    def elf(self) -> Path:
        return self.binary.with_suffix(".elf")

    @classmethod
    def load(cls, key: str) -> Self:
        root = project.root()
        try:
            manifest = tomllib.loads((root / "pixi.toml").read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as error:
            raise ValueError(f"invalid pixi.toml: {error}") from error

        section = f"[tool.v5.program.{key}]"
        programs = {}
        try:
            programs = manifest["tool"]["v5"]["program"]
            settings = programs[key]
        except KeyError:
            available = ", ".join(sorted(programs)) or "(none)"
            raise ValueError(f"unknown program {key!r}. Available programs: {available}") from None
        except TypeError:
            raise ValueError(f"expected a {section} table") from None

        if not isinstance(settings, dict):
            raise ValueError(f"{section} must be a TOML table")

        allowed = {"environment", "target"} | {field.name for field in fields(UploadSettings)}
        unknown = settings.keys() - allowed
        if unknown:
            raise ValueError(f"{section}: unknown settings: {', '.join(sorted(unknown))}")

        if "environment" not in settings:
            raise ValueError(f"{section}: missing environment")
        
        environment = settings.pop("environment")
        target = settings.pop("target", key)
        settings.setdefault("name", key)
        
        try:
            return cls(root, environment, target, UploadSettings.from_toml(**settings))
        except ValueError as error:
            raise ValueError(f"{section}: {error}") from error
