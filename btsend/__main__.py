"""Command line entry point:  python3 -m btsend ..."""
import argparse
import asyncio
import os
import shutil
import subprocess
import sys


def progress(done, total):
    percent = 100 if total == 0 else min(100, done * 100 // total)
    end = "\n" if done >= total else ""
    print(f"\r  {percent:3d}%  {done}/{total} bytes", end=end, flush=True)


def _run(command):
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result


def doctor():
    """Check the local setup and say what to fix."""
    ok = True

    def report(passed, label, fix):
        nonlocal ok
        ok = ok and passed
        print(f"[{'ok' if passed else '!!'}] {label}" + ("" if passed else f"\n     fix: {fix}"))

    for module in ("bleak", "dbus_fast"):
        try:
            __import__(module)
            found = True
        except ImportError:
            found = False
        report(found, f"Python package {module}", "pip install -r requirements.txt")

    has_ctl = shutil.which("bluetoothctl") is not None
    report(has_ctl, "BlueZ (bluetoothctl)", "sudo apt install bluez")
    if has_ctl:
        shown = _run(["bluetoothctl", "show"])
        powered = bool(shown) and "Powered: yes" in shown.stdout
        report(powered, "Bluetooth adapter is powered on",
               "bluetoothctl power on   (also check: rfkill list)")

    obexd = any(os.path.exists(p) for p in
                ("/usr/libexec/bluetooth/obexd", "/usr/lib/bluetooth/obexd",
                 "/usr/libexec/obexd", "/usr/lib/obexd"))
    report(obexd, "obexd installed (needed for Mac and Android)",
           "sudo apt install bluez-obexd   (Fedora: bluez-obexd, Arch: bluez-obex)")
    return 0 if ok else 1


def devices():
    result = _run(["bluetoothctl", "devices", "Paired"])
    if result is None or result.returncode != 0 or not result.stdout.strip():
        result = _run(["bluetoothctl", "paired-devices"])  # older BlueZ
    text = result.stdout.strip() if result else ""
    print(text or "No paired devices found. See the pairing steps in README.md.")
    return 0


async def scan(timeout):
    from .ble import find_receivers

    print(f"Scanning {timeout:.0f} s for BTSend receiver apps ...")
    found = await find_receivers(timeout)
    for device, name in found:
        print(f"  {device.address}  {name}")
    if not found:
        print("  none found (this lists only the receiver app, not Mac/Android OPP)")
    return 0 if found else 1


async def send(args):
    if not os.path.isfile(args.file):
        raise ValueError(f"no such file: {args.file}")
    name = os.path.basename(args.file)
    if args.via == "opp":
        if not args.address:
            raise ValueError("--via opp needs --address (run: python3 -m btsend devices)")
        from .opp import send_opp

        await send_opp(args.address, args.file, progress)
        print(f"\nSUCCESS: BlueZ reports '{name}' as complete. "
              "Open it on the other device to confirm.")
    else:
        from . import protocol
        from .ble import send_ble

        if os.path.getsize(args.file) > protocol.MAX_FILE_BYTES:
            raise ValueError("file is over the 10 MiB BLE limit")
        with open(args.file, "rb") as handle:
            content = handle.read()
        await send_ble(name, content, args.address, args.chunk, progress)
        print(f"SUCCESS: receiver saved '{name}' and verified its SHA-256.")
    return 0


def positive(value):
    number = int(value)
    if not 1 <= number <= 512:
        raise argparse.ArgumentTypeError("must be between 1 and 512")
    return number


def main(argv=None):
    parser = argparse.ArgumentParser(prog="btsend", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor", help="check this Linux machine")
    sub.add_parser("devices", help="list paired devices (for Mac/Android)")
    scanner = sub.add_parser("scan", help="find BTSend receiver apps over BLE")
    scanner.add_argument("--timeout", type=float, default=10.0)
    sender = sub.add_parser("send", help="send one file")
    sender.add_argument("file")
    sender.add_argument("--via", choices=["opp", "ble"], required=True,
                        help="opp = Mac or Android, ble = iPhone or iPad (or Mac app)")
    sender.add_argument("--address", help="Bluetooth address (required for opp)")
    sender.add_argument("--chunk", type=positive, help="BLE bytes per write (for debugging)")
    args = parser.parse_args(argv)

    try:
        if args.command == "doctor":
            return doctor()
        if args.command == "devices":
            return devices()
        if args.command == "scan":
            return asyncio.run(scan(args.timeout))
        return asyncio.run(send(args))
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        return 130
    except Exception as exc:  # one readable line instead of a traceback
        print(f"\nFAILED: {str(exc) or repr(exc)}", file=sys.stderr)
        if isinstance(exc, FileNotFoundError):
            print("Hint: the system Bluetooth service may be missing or stopped. "
                  "Run: python3 -m btsend doctor", file=sys.stderr)
        elif "CreateSession" in str(exc) or "session bus" in str(exc):
            print("Hint: check pairing, Bluetooth Sharing on a Mac, and run: "
                  "systemctl --user restart obex", file=sys.stderr)
        if os.environ.get("BTSEND_DEBUG"):
            raise
        return 1


if __name__ == "__main__":
    sys.exit(main())
