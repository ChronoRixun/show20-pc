"""Wire codecs for CUSA17357 01.00."""

import hashlib
import hmac
import struct

from Crypto.Cipher import AES


IDS = {
    "olServerPublicKey": 0x8DF5477C,
    "olClientSessionKey": 0x729920DF,
    "olAuthLoginPS4": 0x139827CE,
    "olAuthLoginResult": 0x26046C4C,
    "olQueryService": 0xBD9A4E1F,
    "olServiceAnswer": 0x58BF8579,
    "olServiceRegisterClient": 0x9EF7C97F,
    # These messages are sent directly without a service reply callback.
    "olChatRegisterClient": 0xA63977A4,
    "olPushNotificationRegisterClient": 0xCB941D67,
    "olServiceUpdatePresence": 0x01F608D9,
    "olServiceRequest": 0xF77B56EA,
    "olServiceResponse": 0x44B739D2,
    "olServerPing": 0xDB1C0250,
    "olClientPong": 0x157E5F9E,
}
NAMES = {value: name for name, value in IDS.items()}
ACCOUNT_ID = 20000001
PROFILE = "Player"
AUTH_CODE = "Show20LocalAuthorization"
NODE = b"SHOW20-LOCAL-001"

FRAME_HEADER = struct.Struct("<II")
CHUNK_HEADER = struct.Struct("<BBI")
MAX_FRAME = 16 * 1024 * 1024
MAX_CHUNK = 0x8000
SEND_PIECE = 0x7FC0
RAW = 0x08
COMPRESSED = 0x10
PROTECTED = 0x20
KEY_SIZE = 16
KEY_BITS = KEY_SIZE * 8
HASH_ID = 1
CIPHER_ID = 1


class WireError(ValueError):
    pass


def varint(value):
    out = bytearray()
    while value >= 128:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def string(value):
    data = value.encode("utf-8")
    return struct.pack("<I", len(data)) + (varint(len(data)) + data if data else b"")


class Reader:
    def __init__(self, data):
        self.data = data
        self.offset = 0

    def take(self, size):
        end = self.offset + size
        if size < 0 or end > len(self.data):
            raise WireError("short body")
        out = self.data[self.offset:end]
        self.offset = end
        return out

    def u32(self):
        return struct.unpack("<I", self.take(4))[0]

    def u64(self):
        return struct.unpack("<Q", self.take(8))[0]

    def varint(self):
        value = 0
        for shift in range(0, 35, 7):
            byte = self.take(1)[0]
            value |= (byte & 0x7F) << shift
            if byte < 128 and value <= 0xFFFFFFFF:
                return value
        raise WireError("invalid varint")

    def string(self):
        length = self.u32()
        if length == 0:
            return ""
        if length != self.varint():
            raise WireError("mismatched string lengths")
        try:
            return self.take(length).decode("utf-8")
        except UnicodeDecodeError as error:
            raise WireError("invalid UTF-8") from error

    def finish(self):
        if self.offset != len(self.data):
            raise WireError("unexpected trailing bytes")


def frame(name, body=b""):
    length = FRAME_HEADER.size + len(body)
    if length > MAX_FRAME:
        raise WireError("frame too long")
    return FRAME_HEADER.pack(length, IDS[name]) + body


class FrameBuffer:
    def __init__(self):
        self.buffer = bytearray()

    def feed(self, payload):
        self.buffer.extend(payload)
        frames = []
        while len(self.buffer) >= FRAME_HEADER.size:
            size, kind = FRAME_HEADER.unpack_from(self.buffer)
            if not FRAME_HEADER.size <= size <= MAX_FRAME:
                raise WireError(f"invalid frame length {size}")
            if size > len(self.buffer):
                break
            frames.append((kind, bytes(self.buffer[FRAME_HEADER.size:size])))
            del self.buffer[:size]
        return frames


def lz4_decode(data, limit=MAX_CHUNK):
    """Decode one raw LZ4 block within the guest's decompression bound."""
    reader = Reader(data)
    out = bytearray()

    def length(nibble):
        if nibble == 15:
            while True:
                extension = reader.take(1)[0]
                nibble += extension
                if extension != 255:
                    break
        return nibble

    while reader.offset < len(data):
        token = reader.take(1)[0]
        literals = length(token >> 4)
        if len(out) + literals > limit:
            raise WireError("LZ4 output exceeds chunk bound")
        out.extend(reader.take(literals))
        if reader.offset == len(data):
            return bytes(out)
        offset = struct.unpack("<H", reader.take(2))[0]
        if not 0 < offset <= len(out):
            raise WireError("invalid LZ4 match offset")
        match = length(token & 15) + 4
        if len(out) + match > limit:
            raise WireError("LZ4 output exceeds chunk bound")
        for _ in range(match):
            out.append(out[-offset])
    raise WireError("missing final LZ4 literals")


class ChunkCodec:
    def __init__(self, key):
        if len(key) != KEY_SIZE:
            raise WireError("unexpected AES key length")
        iv = bytes([0xA5]) * AES.block_size
        self.tx = AES.new(key, AES.MODE_CBC, iv)
        self.rx = AES.new(key, AES.MODE_CBC, iv)

    def encode(self, payload, *, compressed=False):
        if not 0 < len(payload) <= SEND_PIECE:
            raise WireError("invalid outgoing piece length")
        data = hashlib.sha3_256(payload).digest()[:4] + varint(len(payload)) + payload
        data += bytes(-len(data) % AES.block_size)
        ciphertext = self.tx.encrypt(data)
        flags = RAW | PROTECTED | (COMPRESSED if compressed else 0)
        return CHUNK_HEADER.pack(0xA5, flags, len(ciphertext)) + ciphertext

    def encode_frames(self, frames):
        for start in range(0, len(frames), SEND_PIECE):
            yield self.encode(frames[start:start + SEND_PIECE])

    def decode(self, flags, ciphertext):
        if flags not in (RAW | PROTECTED, RAW | PROTECTED | COMPRESSED):
            raise WireError(f"unexpected protected chunk flags {flags:#04x}")
        if not 0 < len(ciphertext) <= MAX_CHUNK or len(ciphertext) % AES.block_size:
            raise WireError("invalid encrypted chunk length")
        reader = Reader(self.rx.decrypt(ciphertext))
        digest = reader.take(4)
        payload = reader.take(reader.varint())
        padding = reader.take(len(ciphertext) - reader.offset)
        if not payload or len(padding) >= AES.block_size or any(padding):
            raise WireError("invalid chunk data length or padding")
        if not hmac.compare_digest(digest, hashlib.sha3_256(payload).digest()[:4]):
            raise WireError("chunk digest mismatch")
        return lz4_decode(payload) if flags & COMPRESSED else payload


def public_offer(signature, offered_pem):
    header = struct.pack("<IIIII", len(signature), len(offered_pem), HASH_ID, CIPHER_ID, KEY_BITS)
    return frame("olServerPublicKey", header + varint(len(signature)) + signature
                 + varint(len(offered_pem)) + offered_pem)


def parse_session_key(plain):
    reader = Reader(plain)
    if reader.u32() != KEY_SIZE or reader.varint() != KEY_SIZE:
        raise WireError("unexpected session key length")
    key = reader.take(KEY_SIZE)
    if reader.u32() != 0:
        raise WireError("unexpected session key trailer")
    reader.finish()
    return key


def ticket(expiry):
    fields = (PROFILE, "", expiry, "", PROFILE, PROFILE)
    return (struct.pack("<Q", ACCOUNT_ID) + b"".join(map(string, fields)) + b"\0" + NODE
            + string(PROFILE) + string(PROFILE) + bytes(12 + 64))


def service_answer(port):
    return frame("olServiceAnswer", struct.pack("<BHI", 1, port, 0x7F000001)
                 + NODE + struct.pack("<I", 1))


def parse_request(body):
    reader = Reader(body)
    request_id, name, params = reader.u32(), reader.string(), reader.string()
    count = reader.u32()
    if count > 128:
        raise WireError("too many attachment names")
    names = [reader.string() for _ in range(count)]
    if reader.u32() != count or len(set(names)) != count:
        raise WireError("invalid attachment count or names")
    blobs = {key: reader.take(reader.u32()) for key in names}
    reader.finish()
    return request_id, name, params, blobs
