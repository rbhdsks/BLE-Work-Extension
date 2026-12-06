"""Python mirror of the parsing logic in apple-receiver/Receiver.swift.

It exists so the sender can be tested on Linux. Passing these tests does NOT
prove the Swift code works; that needs a real Apple device.
"""
import hashlib

from btsend import protocol


class ReferenceReceiver:
    def __init__(self, limit=protocol.MAX_FILE_BYTES):
        self.limit = limit
        self.notify = lambda data: None
        self.saved = None
        self.reset()

    def reset(self):
        self.buffer = bytearray()
        self.finished = False

    def write(self, data):
        if self.finished:
            raise PermissionError("write not permitted")
        self.buffer += data
        size = protocol.HEADER.size
        if len(self.buffer) < size:
            return
        magic, name_len, file_size, digest = protocol.HEADER.unpack(self.buffer[:size])
        if magic != protocol.MAGIC or not 0 < name_len <= protocol.MAX_NAME_BYTES:
            return self._finish(3)
        if file_size > self.limit:
            return self._finish(4)
        start = size + name_len
        total = start + file_size
        if len(self.buffer) > total:
            return self._finish(3)
        if len(self.buffer) < total:
            return
        content = bytes(self.buffer[start:])
        if hashlib.sha256(content).digest() != digest:
            return self._finish(2)
        self.saved = (bytes(self.buffer[size:start]).decode(), content)
        self._finish(protocol.DONE, len(content))

    def _finish(self, code, received=0):
        self.finished = True
        self.notify(protocol.STATUS.pack(code, received))
