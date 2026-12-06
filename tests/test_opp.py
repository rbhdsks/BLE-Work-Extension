"""Test the OPP client against a fake obexd on a private D-Bus session bus.

Run with:  dbus-run-session -- python3 -m pytest tests/test_opp.py
NEVER run on your normal desktop bus while the real obexd is active.
Skipped unless BTSEND_FAKE_BUS=1 is set.
"""
import asyncio
import os

import pytest
from dbus_fast import Variant
from dbus_fast.aio import MessageBus
from dbus_fast.constants import PropertyAccess
from dbus_fast.errors import DBusError
from dbus_fast.service import ServiceInterface, dbus_property, method

from btsend.opp import OppError, send_opp

pytestmark = pytest.mark.skipif(os.environ.get("BTSEND_FAKE_BUS") != "1",
                                reason="needs an isolated D-Bus session")

SESSION = "/org/bluez/obex/client/session0"
TRANSFER = SESSION + "/transfer0"


class Transfer(ServiceInterface):
    def __init__(self):
        super().__init__("org.bluez.obex.Transfer1")
        self.status = "queued"

    @dbus_property(access=PropertyAccess.READ)
    def Status(self) -> "s":
        return self.status


class Push(ServiceInterface):
    def __init__(self, transfer, script, log):
        super().__init__("org.bluez.obex.ObjectPush1")
        self.transfer, self.script, self.log = transfer, script, log

    @method()
    def SendFile(self, path: "s") -> "oa{sv}":
        self.log.append(("send", path))

        async def play():
            for status in self.script:
                await asyncio.sleep(0.05)
                self.transfer.emit_properties_changed({"Status": status})

        asyncio.get_running_loop().create_task(play())
        return [TRANSFER, {"Status": Variant("s", "queued"), "Size": Variant("t", 5)}]


class Client(ServiceInterface):
    def __init__(self, log, refuse):
        super().__init__("org.bluez.obex.Client1")
        self.log, self.refuse = log, refuse

    @method()
    def CreateSession(self, destination: "s", args: "a{sv}") -> "o":
        if self.refuse:
            raise DBusError("org.bluez.obex.Error.Failed", "Unable to find service record")
        self.log.append(("create", destination, args["Target"].value))
        return SESSION

    @method()
    def RemoveSession(self, session: "o"):
        self.log.append(("remove", session))


def run(tmp_path, script, refuse=False):
    path = tmp_path / "a.txt"
    path.write_text("hello")
    log = []

    async def go():
        bus = await MessageBus().connect()
        transfer = Transfer()
        bus.export("/org/bluez/obex", Client(log, refuse))
        bus.export(SESSION, Push(transfer, script, log))
        bus.export(TRANSFER, transfer)
        await bus.request_name("org.bluez.obex")
        try:
            await send_opp("AA:BB:CC:DD:EE:FF", str(path), idle_timeout=0.5,
                           log=lambda *_: None)
        finally:
            bus.disconnect()

    asyncio.run(asyncio.wait_for(go(), 20))
    return log


def test_success(tmp_path):
    log = run(tmp_path, ["active", "complete"])
    assert log[0] == ("create", "AA:BB:CC:DD:EE:FF", "opp")
    assert log[-1] == ("remove", SESSION)


def test_declined(tmp_path):
    with pytest.raises(OppError, match="declined"):
        run(tmp_path, ["active", "error"])


def test_stall_is_not_success(tmp_path):
    with pytest.raises(OppError, match="no progress"):
        run(tmp_path, ["active"])


def test_refused_session(tmp_path):
    with pytest.raises(OppError, match="CreateSession failed"):
        run(tmp_path, [], refuse=True)


def test_bad_address():
    with pytest.raises(OppError, match="not a Bluetooth address"):
        asyncio.run(send_opp("nonsense", "x"))
