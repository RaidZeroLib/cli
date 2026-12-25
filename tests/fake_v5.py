import asyncio
import struct

from pixi_v5 import transport, v5
from pixi_v5.protocol import AfterUpload, Product


class FakeV5:
    """Answers like a brain (or a controller paired with one) and records what it receives."""

    def __init__(self, product=Product.BRAIN, paired=True, corrupt_replies=0, nack=None):
        self.product = product
        self.paired = paired
        self.tethered = False
        self.flags = 0x14600
        self.window = 512
        self.writes = []
        self.corrupt_replies = corrupt_replies
        self.nack = nack
        self.nack_code = 0xD2
        self.replies = bytearray()
        self.events = []
        self.files = {}
        self.locations = {}
        self.brain_id = 1234
        self.transfer = None
        self.inputs = []
        self.output = b""

    async def connect(self):
        connection = v5.Connection(transport.Transport(*self.streams()))
        if self.product == Product.CONTROLLER:
            await connection.initialize_radio()
        return connection

    def streams(self):
        self.reader = asyncio.StreamReader()
        self.transport = self
        return self.reader, self

    async def drain(self):
        self.reader.feed_data(bytes(self.replies))
        self.replies.clear()

    def is_closing(self):
        return False

    def abort(self):
        self.reader.feed_eof()

    async def wait_closed(self):
        pass

    def write(self, request):
        assert request[:4] == transport.REQUEST_HEADER
        if request[4] == 0xA4:
            flags = self.tethered | (self.paired << 1)
            self._reply(bytes([0xAA, 0x55, 0xA4, 8, 1, 1, 0, 0, 0, self.product, flags, 0]))
            return
        assert request[4] == transport.EXTENDED
        assert transport.crc16(request) == 0
        command, length = request[5], request[6]
        start = 7
        if length & 0x80:
            length, start = (length & 0x7F) << 8 | request[7], 8
        payload = request[start:start + length]
        assert len(request) == start + length + 2
        if command == self.nack:
            self._reply_extended(command, b"", ack=self.nack_code)
            return
        self._reply_extended(command, self._handle(command, payload))

    def _handle(self, command, payload):
        if command == 0x10:
            assert payload in (b"\x01\x00", b"\x01\x01")
            self.flags = 0x14E00 if payload[1] else 0x14600
            self.events.append(("radio", "download" if payload[1] else "pit"))
        elif command == 0x20:
            return struct.pack("<I3x", self.flags)
        elif command == 0x27:
            assert payload[0] == 1 and payload[1] == len(payload[2:]) <= 224
            if payload[2:]:
                self.inputs.append(payload[2:])
            output, self.output = self.output, b""
            return b"\x01" + output
        elif command == 0x18:
            self.events.append(("stop",) if payload[1] else ("run",))
        elif command == 0x22:
            return bytes(17) + struct.pack("<I", self.brain_id)
        elif command == 0x19:
            name = payload[2:].rstrip(bytes(1)).decode()
            if name not in self.files:
                return bytes([0xFF])
            _, data, _ = self.files[name]
            address, link = self.locations[name]
            return struct.pack("<BIII12x24s", bool(link), len(data), address, v5.crc32(data), link)
        elif command == 0x15:
            self.transfer["link"] = payload[2:].rstrip(bytes(1))
        elif command == 0x11:
            fields = struct.unpack("<4B3I4si4s24s", payload)
            assert fields[:4] == (1, 1, 1, 1)
            assert fields[9] == bytes([1, 0, 0, 0])
            name = fields[10].rstrip(b"\0").decode()
            self.transfer = {"name": name, "kind": fields[7].rstrip(b"\0").decode(), "length": fields[4],
                             "address": fields[5], "crc": fields[6], "data": bytearray()}
            return struct.pack("<H2I", self.window, 3 * 1024 * 1024, 0)
        elif command == 0x13:
            (address,) = struct.unpack("<I", payload[:4])
            assert address == self.transfer["address"] + len(self.transfer["data"])
            assert len(payload[4:]) % 4 == 0 and len(payload[4:]) <= self.window
            self.writes.append(len(payload[4:]))
            self.transfer["data"] += payload[4:]
        elif command == 0x12:
            if len(self.transfer["data"]) < self.transfer["length"]:
                assert payload == bytes([AfterUpload.NONE])
                self.transfer = None
                return b""
            data = bytes(self.transfer["data"][:self.transfer["length"]])
            assert v5.crc32(data) == self.transfer["crc"]
            self.locations[self.transfer["name"]] = (self.transfer["address"], self.transfer.get("link", b""))
            self.files[self.transfer["name"]] = (self.transfer["kind"], data, AfterUpload(payload[0]))
            self.events.append(("file", self.transfer["name"]))
        return b""

    def _reply_extended(self, command, data, ack=transport.ACK):
        body = bytes([command, ack]) + data
        length = len(body) + 2
        length_bytes = bytes([0x80 | length >> 8, length & 0xFF]) if length >= 0x80 else bytes([length])
        reply = bytes([0xAA, 0x55, transport.EXTENDED]) + length_bytes + body
        reply += transport.crc16(reply).to_bytes(2, "big")
        if self.corrupt_replies:
            self.corrupt_replies -= 1
            reply = reply[:-1] + bytes([reply[-1] ^ 1])
        self._reply(reply)

    def _reply(self, data):
        self.replies += b"\x13\x37" + data  # bytes before the header are skipped
