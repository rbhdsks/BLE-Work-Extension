import asyncio
import os

import pytest

from btsend import protocol
from btsend.ble import TransferError, transfer
from tests.reference_receiver import ReferenceReceiver


class FakeLink:
    def __init__(self, receiver, corrupt=False, fail_after=None, silent=False):
        self.receiver, self.corrupt = receiver, corrupt
        self.fail_after, self.silent, self.count = fail_after, silent, 0

    async def subscribe(self, callback):
        self.receiver.reset()
        self.receiver.notify = (lambda d: None) if self.silent else callback

    async def write(self, data):
        self.count += 1
        if self.fail_after and self.count > self.fail_after:
            raise ConnectionError("link lost")
        if self.corrupt and self.count == 3:
            data = bytes([data[0] ^ 1]) + data[1:]
        self.receiver.write(data)


def run(link, content=b"hello\n" * 100, name="hello.txt", chunk=20, timeout=1.0):
    asyncio.run(transfer(link, name, content, chunk, timeout=timeout))


@pytest.mark.parametrize("chunk", [1, 20, 41, 42, 182, 512])
def test_roundtrip_at_every_packet_size(chunk):
    receiver, content = ReferenceReceiver(), os.urandom(3000)
    run(FakeLink(receiver), content, chunk=chunk)
    assert receiver.saved == ("hello.txt", content)


def test_empty_file_and_unicode_name():
    receiver = ReferenceReceiver()
    run(FakeLink(receiver), b"", "नेपाल.txt")
    assert receiver.saved == ("नेपाल.txt", b"")


def test_corruption_is_reported():
    with pytest.raises(TransferError, match="checksum"):
        run(FakeLink(ReferenceReceiver(), corrupt=True))


def test_receiver_limit_is_reported():
    with pytest.raises(TransferError, match="larger"):
        run(FakeLink(ReferenceReceiver(limit=10)))


def test_dropped_link_is_not_success():
    with pytest.raises(TransferError, match="write failed"):
        run(FakeLink(ReferenceReceiver(), fail_after=4))


def test_missing_confirmation_is_not_success():
    with pytest.raises(TransferError, match="never confirmed"):
        run(FakeLink(ReferenceReceiver(), silent=True), timeout=0.2)


def test_retry_after_dropped_link():
    receiver = ReferenceReceiver()
    with pytest.raises(TransferError):
        run(FakeLink(receiver, fail_after=4))
    run(FakeLink(receiver))
    assert receiver.saved[0] == "hello.txt"


def test_long_names_are_clipped_and_keep_extension():
    clipped = protocol.clip_name("é" * 300 + ".txt")
    assert len(clipped) <= protocol.MAX_NAME_BYTES
    assert clipped.decode().endswith(".txt")


def test_oversize_file_refused():
    with pytest.raises(ValueError):
        protocol.build_stream("big.bin", bytes(protocol.MAX_FILE_BYTES + 1))


def test_swift_and_python_constants_match():
    swift = open(os.path.join(os.path.dirname(__file__), "..",
                              "apple-receiver", "Receiver.swift")).read()
    for uuid in (protocol.SERVICE_UUID, protocol.DATA_UUID, protocol.STATUS_UUID):
        assert uuid in swift
    assert f"headerSize = {protocol.HEADER.size}" in swift
    assert f"maxNameBytes = {protocol.MAX_NAME_BYTES}" in swift
