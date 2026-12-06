"""The small wire format used by the BLE transport (iPhone, iPad, Mac app).

The sender writes one continuous byte stream into the DATA characteristic,
cut into pieces of any size:

    magic  "BTS1"      4 bytes
    name length        2 bytes, big endian
    file size          4 bytes, big endian
    SHA-256 of file   32 bytes
    file name          UTF-8
    file content

The receiver answers once on the STATUS characteristic (notify):

    status code        1 byte
    bytes received     4 bytes, big endian

Subscribing to STATUS resets the receiver, so every attempt starts clean.
These constants must match apple-receiver/Receiver.swift.
"""
import hashlib
import struct

SERVICE_UUID = "7e1a0001-5b3c-4d8e-9f21-6a2b8c4d9e10"
DATA_UUID = "7e1a0002-5b3c-4d8e-9f21-6a2b8c4d9e10"
STATUS_UUID = "7e1a0003-5b3c-4d8e-9f21-6a2b8c4d9e10"

MAGIC = b"BTS1"
HEADER = struct.Struct(">4sHI32s")
STATUS = struct.Struct(">BI")
MAX_NAME_BYTES = 200
MAX_FILE_BYTES = 10 * 1024 * 1024

DONE = 1
MESSAGES = {
    DONE: "saved and checksum verified",
    2: "checksum mismatch, the file was discarded",
    3: "receiver rejected the header",
    4: "file is larger than the receiver allows",
    5: "receiver could not save the file",
}


def clip_name(name: str) -> bytes:
    """UTF-8 encode a file name, shortening it but keeping the extension."""
    raw = name.encode("utf-8", "replace")
    if len(raw) <= MAX_NAME_BYTES:
        return raw
    stem, dot, ext = name.rpartition(".")
    suffix = (dot + ext).encode("utf-8", "replace")
    if not dot or len(suffix) > 20:
        stem, suffix = name, b""
    room = MAX_NAME_BYTES - len(suffix)
    head = stem.encode("utf-8", "replace")[:room].decode("utf-8", "ignore")
    return head.encode("utf-8") + suffix


def build_stream(name: str, content: bytes) -> bytes:
    if len(content) > MAX_FILE_BYTES:
        raise ValueError(f"BLE transfers are limited to {MAX_FILE_BYTES} bytes")
    encoded = clip_name(name)
    if not encoded:
        raise ValueError("file name is empty")
    digest = hashlib.sha256(content).digest()
    return HEADER.pack(MAGIC, len(encoded), len(content), digest) + encoded + content
