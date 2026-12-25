"""V5 protocol types, payload formats, and errors."""

import struct
from dataclasses import dataclass
from enum import IntEnum, IntFlag, StrEnum
from typing import Self

PROGRAM_ADDRESS = 0x03800000
FLASH_LIMIT = 3 << 20
FILE_VERSION = bytes((1, 0, 0, 0))  # major, minor, build, beta


class Command(IntEnum):
    FILE_CONTROL = 0x10
    FILE_INIT = 0x11
    FILE_EXIT = 0x12
    FILE_WRITE = 0x13
    FILE_LINK = 0x15
    PROGRAM = 0x18
    FILE_INFO = 0x19
    SYSTEM_FLAGS = 0x20
    SYSTEM_STATUS = 0x22
    USER_FIFO = 0x27
    SLOTS_1_TO_4 = 0x31
    SLOTS_5_TO_8 = 0x32
    PRODUCT = 0xA4


class ControllerCommand(IntEnum):
    COMPETITION_CONTROL = 0xC1


class CompetitionMode(IntEnum):
    DRIVER = 8
    AUTONOMOUS = 10
    DISABLED = 11


class CompetitionFlags(IntFlag):
    CONNECTED = 1
    DISABLED = 2
    AUTONOMOUS = 4


class Product(IntEnum):
    BRAIN = 0x10
    CONTROLLER = 0x11


class ProductFlags(IntFlag):
    TETHERED = 0x01
    RADIO_CONNECTED = 0x02


class SystemFlags(IntFlag):
    DOWNLOAD = 0x0800


class FileControlGroup(IntEnum):
    RADIO = 1


class RadioRequest(IntEnum):
    PIT = 0
    DOWNLOAD = 1


class ProgramAction(IntEnum):
    RUN = 0
    STOP = 0x80


class FileOperation(IntEnum):
    UPLOAD = 1


class FileTarget(IntEnum):
    QSPI = 1


class FileVendor(IntEnum):
    USER = 0x01


class FileOptions(IntFlag):
    OVERWRITE = 1


class ExtensionType(IntEnum):
    BINARY = 0x00


class AfterUpload(IntEnum):
    NONE = 0
    RUN = 1
    SCREEN = 3

    @classmethod
    def parse(cls, value: str) -> Self:
        for action in cls:
            if action.name.lower() == value:
                return action
        choices = ", ".join(action.name.lower() for action in cls)
        raise ValueError(f"unknown after action {value!r}. Choose from {choices}")


class Icon(StrEnum):
    VEX_CODING_STUDIO = "USER000x.bmp"
    X = "USER001x.bmp"
    QUESTION = "USER002x.bmp"  # Missing icons display a question mark.
    PIZZA = "USER003x.bmp"
    CLAWBOT = "USER010x.bmp"
    ROBOT = "USER011x.bmp"
    POWER = "USER012x.bmp"
    PLANET = "USER013x.bmp"
    ALIEN = "USER027x.bmp"
    UFO = "USER029x.bmp"
    CUP_IN_FIELD = "USER050x.bmp"
    CUP_AND_BALL = "USER051x.bmp"
    MATLAB = "USER901x.bmp"
    PROS = "USER902x.bmp"
    ROBOT_MESH = "USER903x.bmp"
    ROBOT_MESH_CPP = "USER911x.bmp"
    ROBOT_MESH_BLOCKLY = "USER912x.bmp"
    ROBOT_MESH_FLOWOL = "USER913x.bmp"
    ROBOT_MESH_JS = "USER914x.bmp"
    ROBOT_MESH_PYTHON = "USER915x.bmp"
    CODE_FILE = "USER920x.bmp"
    VEXCODE_BRACKETS = "USER921x.bmp"
    VEXCODE_BLOCKS = "USER922x.bmp"
    VEXCODE_PYTHON = "USER925x.bmp"
    VEXCODE_CPP = "USER926x.bmp"

    @classmethod
    def from_number(cls, number: int) -> Self:
        """Resolve a Brain catalog icon, including duplicate VEXos bitmaps."""
        if number == 910:
            return cls.ROBOT_MESH
        if number in (923, 924, 999):
            return cls.CODE_FILE
        return cls(f"USER{number:03d}x.bmp")

    @classmethod
    def parse(cls, value: str) -> Self:
        for icon in cls:
            if icon.name.lower() == value:
                return icon
        raise ValueError(f"unknown icon {value!r}. Choose from {', '.join(icon.name.lower() for icon in cls)}")


@dataclass(frozen=True)
class ProductInfo:
    product: Product
    flags: ProductFlags

    _STRUCT = struct.Struct("<5xBB")  # Skip the version fields.

    @classmethod
    def decode(cls, data: bytes) -> Self:
        if len(data) < cls._STRUCT.size:
            raise V5Error("incomplete product reply")

        product, flags = cls._STRUCT.unpack_from(data)
        return cls(Product(product), ProductFlags(flags))

    @property
    def connected(self) -> bool:
        return bool(self.flags & (ProductFlags.TETHERED | ProductFlags.RADIO_CONNECTED))


@dataclass(frozen=True)
class SystemInfo:
    """Approximate percentages and the raw program ID (0 idle, 1-8 user slots)."""

    flags: SystemFlags
    brain_battery: int
    controller_battery: int
    partner_battery: int
    radio_quality: int
    current_program: int

    _STRUCT = struct.Struct("<IBBB")

    @classmethod
    def decode(cls, data: bytes) -> Self:
        if len(data) < cls._STRUCT.size:
            raise V5Error("incomplete system info")

        flags, batteries, radio, program = cls._STRUCT.unpack_from(data)
        # VEXos rounds each percentage to the nearest 8, so 100 encodes as 13.
        def percent(level: int) -> int:
            return min(level * 8, 100)

        return cls(
            flags=SystemFlags(flags),
            brain_battery=percent(batteries & 0x0F),
            controller_battery=percent(batteries >> 4),
            partner_battery=percent(radio >> 4),
            radio_quality=percent(radio & 0x0F),
            current_program=program,
        )


@dataclass(frozen=True)
class ProgramSlot:
    slot: int
    name: str
    icon: Icon | None

    _HEADER = struct.Struct("<HB")

    @classmethod
    def decode(cls, occupied: int, data: bytes) -> list[Self]:
        """Decode four local slots using the low four bits of the occupancy mask."""
        offset = 0
        slots = []
        for slot in range(1, 5):
            if not occupied & (1 << (slot - 1)):
                continue
            if len(data) - offset < cls._HEADER.size:
                raise V5Error(f"incomplete entry for slot {slot}")

            icon_number, length = cls._HEADER.unpack_from(data, offset)
            offset += cls._HEADER.size
            end = offset + length
            if end > len(data) or (length and data[end - 1] != 0):
                raise V5Error(f"invalid name for slot {slot}")

            name = data[offset:end].removesuffix(b"\0").decode(errors="replace")
            try:
                icon = Icon.from_number(icon_number)
            except ValueError:
                icon = None

            slots.append(cls(slot, name, icon))
            offset = end

        return slots


@dataclass(frozen=True)
class SystemStatus:
    brain_id: int | None = None
    competition: CompetitionFlags | None = None

    _HEADER_SIZE = 17  # Reserved byte and four version fields.

    @classmethod
    def decode(cls, data: bytes) -> Self:
        if len(data) < cls._HEADER_SIZE:
            raise V5Error("incomplete system status")
        details = data[cls._HEADER_SIZE:]
        if len(details) < 4:
            return cls()
        brain_id = int.from_bytes(details[:4], "little") or None
        if len(details) < 8:
            return cls(brain_id)

        controls = (int.from_bytes(details[4:8], "little") >> 20) & 7
        return cls(brain_id, CompetitionFlags(controls))


@dataclass(frozen=True)
class FileInitReply:
    window_size: int

    _STRUCT = struct.Struct("<H8x")  # Skip file size and CRC.

    @classmethod
    def decode(cls, data: bytes) -> Self:
        if len(data) != cls._STRUCT.size:
            raise V5Error("invalid file transfer reply")

        return cls(*cls._STRUCT.unpack(data))


@dataclass(frozen=True)
class FileMetadata:
    name: str
    size: int
    address: int
    crc: int
    link: str | None = None

    _HEADER = struct.Struct("<BIII12x")  # Skip file type, timestamp and version.
    _LINK = struct.Struct("<24s")

    @classmethod
    def decode(cls, name: str, data: bytes) -> Self | None:
        """Decode a FILE_INFO reply for the requested name."""
        if data.startswith(b"\xff"):
            return None
        if len(data) < cls._HEADER.size:
            raise V5Error("incomplete file metadata")

        vendor, size, address, crc = cls._HEADER.unpack_from(data)
        if vendor == FileVendor.USER and len(data) < cls._HEADER.size + cls._LINK.size:
            raise V5Error("incomplete linked filename")
        if vendor not in (0, FileVendor.USER) or size == 0xFFFFFFFF:
            return None

        link = None
        if vendor == FileVendor.USER:
            (raw,) = cls._LINK.unpack_from(data, cls._HEADER.size)
            link = raw.partition(b"\0")[0].decode("ascii", errors="replace")
        return cls(name, size, address, crc, link)

    def encode_upload(self, timestamp: int) -> bytes:
        """Build a FILE_INIT payload with a timestamp in seconds since the VEX epoch."""
        kind = self.name.rsplit(".", 1)[-1]
        return struct.pack(
            "<4B3I3sBi4s24s",
            FileOperation.UPLOAD, FileTarget.QSPI, FileVendor.USER, FileOptions.OVERWRITE,
            self.size, self.address, self.crc,
            kind.encode(), ExtensionType.BINARY, timestamp, FILE_VERSION, self.name.encode(),
        )


class NackCode(IntEnum):
    """V5 device rejection codes and their diagnostic messages."""

    message: str

    def __new__(cls, code: int, message: str):
        member = int.__new__(cls, code)
        member._value_ = code
        member.message = message
        return member

    PACKET_TIMEOUT = 0x00, "packet timed out"
    INTERNAL_WRITE_ERROR = 0x01, "internal write error"
    FIELD_CONTROL_REJECTED = 0x78, "controller rejected field control"
    REQUEST_CRC = 0xCE, "CRC error in the request"
    INVALID_PACKET_LENGTH = 0xD0, "invalid packet length"
    TRANSFER_TOO_LARGE = 0xD1, "transfer too large"
    PROGRAM_CRC = 0xD2, "program CRC error"
    FILE_ERROR = 0xD3, "program file error"
    TRANSFER_NOT_INITIALIZED = 0xD4, "transfer not initialized"
    INVALID_INITIALIZATION = 0xD5, "initialization invalid for this function"
    UNALIGNED_DATA = 0xD6, "data not a multiple of 4 bytes"
    ADDRESS_MISMATCH = 0xD7, "packet address does not match"
    SIZE_MISMATCH = 0xD8, "downloaded size does not match"
    DIRECTORY_NOT_FOUND = 0xD9, "directory does not exist"
    USER_FILE_LIMIT = 0xDA, "user file limit reached"
    FILE_EXISTS = 0xDB, "file exists"
    FILESYSTEM_FULL = 0xDC, "filesystem full"
    GENERAL_ERROR = 0xFF, "general error"


class V5Error(Exception):
    """A V5 operation failed."""


class CommunicationError(V5Error):
    """A reply was missing, corrupted or out of sequence."""


class Nack(V5Error):
    """The device explicitly rejected a command."""

    def __init__(self, command: IntEnum, code: int):
        self.command = command
        try:
            self.code = NackCode(code)
            reason = self.code.message
        except ValueError:
            self.code = code
            reason = f"error {code:#04x}"
        super().__init__(f"{command.name} failed: {reason}")
