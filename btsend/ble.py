"""BLE transport: Linux is the central, the receiver app is the peripheral."""
import asyncio

from . import protocol


class TransferError(Exception):
    pass


async def transfer(link, name, content, chunk_size, progress=None, timeout=30.0):
    """Send one file over `link` and wait for the receiver to confirm it.

    `link` needs two coroutines: subscribe(callback) and write(data).
    write() must wait for the other side to acknowledge, which gives us
    ordering and flow control without any extra protocol.

    Returns only when the receiver reports DONE. Anything else raises.
    """
    if chunk_size < 1:
        raise ValueError("chunk size must be positive")
    stream = protocol.build_stream(name, content)
    reply = asyncio.get_running_loop().create_future()

    def on_status(data):
        if not reply.done():
            reply.set_result(bytes(data))

    await link.subscribe(on_status)

    for start in range(0, len(stream), chunk_size):
        if reply.done():  # receiver gave up early, stop sending
            break
        try:
            await asyncio.wait_for(link.write(stream[start:start + chunk_size]), timeout)
        except Exception as exc:
            # If the receiver told us why, report that instead of the ATT error.
            await asyncio.wait([reply], timeout=1.0)
            if reply.done():
                break
            raise TransferError(f"write failed at byte {start}: {exc!r}") from exc
        if progress:
            progress(min(start + chunk_size, len(stream)), len(stream))

    try:
        data = await asyncio.wait_for(asyncio.shield(reply), timeout)
    except asyncio.TimeoutError:
        raise TransferError(
            "all data was sent but the receiver never confirmed it; "
            "treat the transfer as failed"
        ) from None

    if len(data) != protocol.STATUS.size:
        raise TransferError(f"unreadable status from receiver: {data.hex()}")
    code, received = protocol.STATUS.unpack(data)
    if code != protocol.DONE:
        raise TransferError(protocol.MESSAGES.get(code, f"unknown status {code}"))
    if received != len(content):
        raise TransferError(f"receiver got {received} bytes, expected {len(content)}")


class BleakLink:
    def __init__(self, client):
        self.client = client

    async def subscribe(self, callback):
        await self.client.start_notify(
            protocol.STATUS_UUID, lambda _char, data: callback(data)
        )

    async def write(self, data):
        await self.client.write_gatt_char(protocol.DATA_UUID, data, response=True)


async def find_receivers(timeout=10.0):
    """Return [(device, advertised_name)] for every nearby receiver."""
    from bleak import BleakScanner

    found = await BleakScanner.discover(
        timeout=timeout, return_adv=True, service_uuids=[protocol.SERVICE_UUID]
    )
    return [
        (device, adv.local_name or device.name or "(no name)")
        for device, adv in found.values()
        if protocol.SERVICE_UUID in [u.lower() for u in adv.service_uuids]
    ]


async def _negotiated_chunk(char, wait=3.0):
    # BlueZ can report the 20 byte default for a moment after connecting.
    loop = asyncio.get_running_loop()
    deadline = loop.time() + wait
    while char.max_write_without_response_size <= 20 and loop.time() < deadline:
        await asyncio.sleep(0.2)
    return min(char.max_write_without_response_size, 512)


async def send_ble(name, content, address=None, chunk_size=None, progress=None,
                   scan_timeout=10.0, log=print):
    from bleak import BleakClient

    protocol.build_stream(name, content)  # fail on size before touching the radio

    receivers = await find_receivers(scan_timeout)
    if address:
        receivers = [r for r in receivers if r[0].address.upper() == address.upper()]
    if not receivers:
        raise TransferError(
            "no receiver found. Is the BTSend app open on screen, "
            "with Bluetooth allowed?"
        )
    if len(receivers) > 1:
        listing = ", ".join(f"{n} [{d.address}]" for d, n in receivers)
        raise TransferError(f"several receivers found, pick one with --address: {listing}")

    device, label = receivers[0]
    log(f"Connecting to {label} [{device.address}] ...")
    async with BleakClient(device, timeout=20.0) as client:
        char = client.services.get_characteristic(protocol.DATA_UUID)
        if char is None:
            raise TransferError("connected, but the DATA characteristic is missing")
        size = chunk_size or await _negotiated_chunk(char)
        log(f"Connected. Writing {size} bytes per packet.")
        await transfer(BleakLink(client), name, content, size, progress)
