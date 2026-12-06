"""Run the sender over a real ATT/GATT stack with virtual radios (Google Bumble).

This exercises GATT writes and notifications. It does not exercise bleak,
BlueZ, real radios, or the Swift app. Skipped if Bumble is not installed.
"""
import asyncio
import os

import pytest

pytest.importorskip("bumble")

from bumble.controller import Controller
from bumble.device import Device, Peer
from bumble.gatt import Characteristic, CharacteristicValue, Service
from bumble.hci import Address
from bumble.host import Host
from bumble.link import LocalLink
from bumble.transport.common import AsyncPipeSink

from btsend import protocol
from btsend.ble import transfer
from tests.reference_receiver import ReferenceReceiver


def make_device(name, address, link):
    controller = Controller(name, link=link)
    host = Host(controller, AsyncPipeSink(controller))
    device = Device(name=name, address=Address(address))
    device.host = host
    return device


async def scenario(content):
    radio = LocalLink()
    phone = make_device("BTSend", "F0:F1:F2:F3:F4:F5", radio)
    laptop = make_device("linux", "C0:C1:C2:C3:C4:C5", radio)
    receiver = ReferenceReceiver()

    status = Characteristic(protocol.STATUS_UUID, Characteristic.Properties.NOTIFY,
                            Characteristic.READABLE, b"")
    data = Characteristic(protocol.DATA_UUID, Characteristic.Properties.WRITE,
                          Characteristic.WRITEABLE,
                          CharacteristicValue(write=lambda conn, v: receiver.write(v)))
    phone.add_service(Service(protocol.SERVICE_UUID, [data, status]))
    receiver.notify = lambda v: asyncio.ensure_future(phone.notify_subscribers(status, v))

    await phone.power_on()
    await laptop.power_on()
    await phone.start_advertising()
    connection = await laptop.connect(phone.random_address)
    peer = Peer(connection)
    mtu = await peer.request_mtu(185)
    await peer.discover_services()
    await peer.discover_characteristics()
    remote_data = peer.get_characteristics_by_uuid(data.uuid)[0]
    remote_status = peer.get_characteristics_by_uuid(status.uuid)[0]

    class Link:
        async def subscribe(self, callback):
            await remote_status.subscribe(callback)

        async def write(self, value):
            await remote_data.write_value(value, with_response=True)

    await transfer(Link(), "hello.txt", content, mtu - 3, timeout=10)
    await connection.disconnect()
    return receiver.saved


@pytest.mark.parametrize("size", [95, 100_000])
def test_file_crosses_virtual_ble_link(size):
    content = os.urandom(size)
    assert asyncio.run(asyncio.wait_for(scenario(content), 60)) == ("hello.txt", content)
