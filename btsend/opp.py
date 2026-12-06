"""Classic Bluetooth Object Push (OPP), for Mac and Android.

The Bluetooth work is done by BlueZ's `obexd` daemon. We drive it over D-Bus:
  https://github.com/bluez/bluez  (see the org.bluez.obex client API docs)
"""
import asyncio
import os
import re

from dbus_fast import BusType, Message, MessageType, Variant
from dbus_fast.aio import MessageBus

SERVICE = "org.bluez.obex"
ROOT = "/org/bluez/obex"
TRANSFER_IFACE = "org.bluez.obex.Transfer1"
PROPS_IFACE = "org.freedesktop.DBus.Properties"
MAC_ADDRESS = re.compile(r"^[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}$")


class OppError(Exception):
    pass


async def _call(bus, path, interface, member, signature="", body=(),
                destination=SERVICE, timeout=60.0):
    message = Message(destination=destination, path=path, interface=interface,
                      member=member, signature=signature, body=list(body))
    try:
        reply = await asyncio.wait_for(bus.call(message), timeout)
    except asyncio.TimeoutError:
        raise OppError(f"{member} timed out") from None
    if reply.message_type == MessageType.ERROR:
        detail = reply.body[0] if reply.body else ""
        raise OppError(f"{member} failed: {reply.error_name} {detail}".strip())
    return reply.body


async def send_opp(address, path, progress=None, idle_timeout=90.0, log=print):
    """Push `path` to a paired device. Returns only on Status == complete."""
    if not MAC_ADDRESS.match(address):
        raise OppError(f"not a Bluetooth address: {address!r}")
    path = os.path.abspath(path)

    try:
        bus = await MessageBus(bus_type=BusType.SESSION).connect()
    except Exception as exc:
        raise OppError(f"cannot reach the D-Bus session bus: {exc}") from exc

    # obexd can finish a small file and delete the transfer object before we
    # could poll it, so we listen for signals from before the send starts.
    seen = {}
    changed = asyncio.Event()

    def on_message(msg):
        if (msg.message_type == MessageType.SIGNAL and msg.interface == PROPS_IFACE
                and msg.member == "PropertiesChanged" and msg.body[0] == TRANSFER_IFACE):
            state = seen.setdefault(msg.path, {})
            state.update({k: v.value for k, v in msg.body[1].items()})
            changed.set()

    session = None
    try:
        bus.add_message_handler(on_message)
        await _call(bus, "/org/freedesktop/DBus", "org.freedesktop.DBus", "AddMatch", "s",
                    [f"type='signal',sender='{SERVICE}',interface='{PROPS_IFACE}'"],
                    destination="org.freedesktop.DBus")

        log(f"Opening Object Push session to {address} ...")
        (session,) = await _call(bus, ROOT, "org.bluez.obex.Client1", "CreateSession",
                                 "sa{sv}", [address, {"Target": Variant("s", "opp")}])

        transfer, props = await _call(bus, session, "org.bluez.obex.ObjectPush1",
                                      "SendFile", "s", [path])
        initial = {k: v.value for k, v in props.items()}
        state = seen.setdefault(transfer, {})
        for key, value in initial.items():
            state.setdefault(key, value)  # a newer signal wins over the reply
        total = initial.get("Size") or os.path.getsize(path)
        log("Waiting for the other device. Tap Accept there if it asks.")

        while True:
            changed.clear()
            status = state.get("Status")
            if progress and "Transferred" in state:
                progress(state["Transferred"], total)
            if status == "complete":
                return
            if status == "error":
                raise OppError("the transfer failed: it was declined, cancelled, "
                               "or the connection dropped")
            try:
                await asyncio.wait_for(changed.wait(), idle_timeout)
            except asyncio.TimeoutError:
                raise OppError(f"no progress for {idle_timeout:.0f} s "
                               f"(last status: {status})") from None
    finally:
        if session:
            try:
                await _call(bus, ROOT, "org.bluez.obex.Client1", "RemoveSession",
                            "o", [session], timeout=5.0)
            except OppError:
                pass  # the session is often gone already
        bus.disconnect()
