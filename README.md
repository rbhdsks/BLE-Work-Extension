# btsend

Send a file from a Linux computer to a Mac, Android device, iPad or iPhone over Bluetooth.

## Status: read this first

**No transfer to a real device has been tested yet.** It was built on a cloud Linux machine with no Bluetooth radio.

| Part | What was checked | Still untested |
|---|---|---|
| BLE sender logic | Unit tests: packet sizes 1 to 512 bytes, corruption, dropped link, missing reply, retry | `bleak` + BlueZ on a real radio |
| BLE over GATT | 95 B and 100 KB files over Google Bumble's virtual radios | Real range, speed, packet size |
| Mac / Android sender | Tests against a **fake** `obexd` (success, decline, stall, refusal). Real `obexd` 5.72 accepted the `CreateSession` call format, then failed with no radio | `SendFile` and a real transfer |
| iPhone / iPad / Mac app | Reviewed by eye. UUIDs and size constants checked against Python | **Never compiled or run** |

The receiver used in tests is a Python copy of the Swift parsing logic. It does not test the Swift code.

## Which method for which device

| Target | Command | Software needed on the target |
|---|---|---|
| Android | `--via opp` | None |
| Mac | `--via opp` | None (turn on Bluetooth Sharing) |
| iPad | `--via ble` | The receiver app in `apple-receiver/` |
| iPhone | `--via ble` | The same app |

- **OPP** (Object Push) is the classic Bluetooth "send file" feature.
- **iPhone and iPad don't support it.** It is not in [Apple's list of supported profiles](https://support.apple.com/HT204387). So they need an app that speaks Bluetooth Low Energy (BLE).
- This is not AirDrop.

## 1. Set up Linux (once)

Needs Python 3.9 or newer (tested on 3.13 only) and BlueZ.

```bash
# Ubuntu / Debian
sudo apt install bluez bluez-obexd python3-venv

# inside the unzipped btsend folder
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python3 -m btsend doctor
```

Package names for `obexd`: Fedora `bluez-obexd`, Arch `bluez-obex`.

Run every command from the `btsend` folder with the virtual environment active. Don't use `sudo`: OPP uses your user's D-Bus session. A VM or WSL often has no usable Bluetooth, so use a normal Linux install.

## 2. Send to Android or Mac

### Prepare the target

- **Android:** turn Bluetooth on and open the Bluetooth settings screen so it is visible.
- **Mac:** open System Settings > General > Sharing, turn on **Bluetooth Sharing**, and check its options ([Apple's guide](https://support.apple.com/en-jo/guide/mac-help/mchlp1673/mac)). Keep the Bluetooth settings page open while pairing.

### Pair (once per device)

```bash
bluetoothctl
```

Then type these inside it, using the address that `scan on` shows:

```text
power on
agent on
default-agent
scan on
pair AA:BB:CC:DD:EE:FF
trust AA:BB:CC:DD:EE:FF
scan off
quit
```

Confirm the code on both devices. Your desktop's Bluetooth settings window works for pairing too.

### Send

```bash
systemctl --user start obex
python3 -m btsend devices
python3 -m btsend send samples/hello.txt --via opp --address AA:BB:CC:DD:EE:FF
```

Accept the prompt on the target. On Android the file is usually in Downloads (sometimes a `Bluetooth` subfolder). On a Mac it goes to the folder set in Bluetooth Sharing, usually Downloads.

## 3. Send to iPad or iPhone

You do **not** pair these in Bluetooth settings. The app and the script connect directly.

### Install the receiver app

You need two files: `apple-receiver/Receiver.swift` and `apple-receiver/BTSendReceiverApp.swift`. They target iOS/iPadOS 16+ or macOS 13+.

**Option A: Xcode on your Mac (iPhone or iPad)**

1. Create a new project: iOS > App, interface SwiftUI, language Swift. Name it `BTSend`.
2. Delete the generated `...App.swift` and `ContentView.swift`. Two `@main` entries will not compile.
3. Drag in the two files. Tick "Copy items if needed" and the app target.
4. In the target's **Info** tab, add `Privacy - Bluetooth Always Usage Description` with the text `Receive files from my computer`. **Without this the app crashes on launch.**
5. Set the minimum deployment version to 16.0 or newer.
6. Under **Signing & Capabilities**, pick your team. A free Apple ID works for testing on your own device, but the install expires after 7 days; then run it again.
7. Plug in the device, select it, and press Run. Follow the prompts to enable Developer Mode or trust the developer.

**Option B: Swift Playground on iPad (no Mac needed, iPad only)**

1. Create a new **App** playground.
2. Replace the template code with the two files (delete the template's own `@main` file and `ContentView`).
3. In the app settings, add the **Bluetooth** capability ([Apple's guide](https://support.apple.com/en-lb/guide/playgrounds-ipad/itc65b2d9a15/ipados)).
4. Run it.

### Send

1. Open the app, allow Bluetooth, and wait for **Ready**. Keep it on screen and the device unlocked.
2. On Linux:

```bash
python3 -m btsend scan
python3 -m btsend send samples/hello.txt --via ble
```

If several receivers show up, add `--address` with the one from `scan`.

The file appears in the app with a text preview. Tap the share button to save it to Files. Deleting the app deletes the files still inside it.

**BLE on a Mac:** you can also make a macOS app from the same two files. In Xcode, add the Bluetooth usage description and, under App Sandbox, tick **Bluetooth**. This is a useful first test of the app.

## What counts as success

| Output | Meaning |
|---|---|
| BLE `SUCCESS` | The app saved the file and its SHA-256 matched |
| OPP `SUCCESS` | BlueZ reported the transfer complete. Open the file on the target to confirm |
| `FAILED: ...` | Treat the file as not delivered. Check the target before retrying |

If the BLE link drops after the file is saved but before the reply arrives, you see `FAILED` although the file is there. Sending again saves a second copy; nothing is overwritten.

## Suggested test order

1. `python3 -m btsend doctor`
2. Android with `samples/hello.txt`
3. Mac with OPP
4. iPad or iPhone with BLE

On each, compare the received text with the original. For a stricter check, copy the file back or run `sha256sum` (Linux) and `shasum -a 256` (Mac).

## Troubleshooting

| Problem | Try |
|---|---|
| Adapter not powered | `rfkill unblock bluetooth`, then `bluetoothctl power on` |
| `CreateSession failed` | Check pairing, address and range. Mac: Bluetooth Sharing on. Run `systemctl --user restart obex` |
| `ServiceUnknown` for `org.bluez.obex` | Install `obexd`, then `systemctl --user start obex` |
| Permission error from `obexd` | Move the file to a folder under your home directory. For logs: `journalctl --user -u obex` |
| No receiver found | App open and says Ready, permission allowed, devices close. Restart Bluetooth on both. Close other apps connected to the receiver |
| BLE write fails or stalls | Retry with `--chunk 180`, then `--chunk 20` |
| BLE is slow | Expected: every packet waits for a reply. Start with small files |
| Xcode actor isolation errors | Set Swift Language Version to 5 and Default Actor Isolation to `nonisolated` (if shown) |
| Need a full Python error | Prefix the command with `BTSEND_DEBUG=1` |

## Security

**The BLE path is for testing. Don't send anything private with it.**

- The app doesn't require pairing or encryption, so file data should be assumed sniffable.
- The sender isn't authenticated. Anyone nearby who knows the protocol can send files while the app is open.
- The sender connects to any device advertising the service ID, so another device could pose as your receiver.
- SHA-256 detects damaged data. It does **not** prove who sent it.
- The app limits files to 10 MiB, strips folder paths from names, never overwrites, and handles one sender at a time. A nearby device could still occupy that slot.

A good next step is application-level encryption with a code compared on both screens. For OPP, security comes from your Bluetooth pairing and stack.

## How the code is organised

```text
btsend/
  btsend/__main__.py   commands: doctor, devices, scan, send
  btsend/opp.py        Mac and Android: drives BlueZ obexd over D-Bus
  btsend/ble.py        BLE: find receiver, send, wait for confirmation
  btsend/protocol.py   BLE UUIDs, wire format, limits
  apple-receiver/      SwiftUI app and BLE receiver
  tests/               automated tests
  samples/hello.txt    your first test file
```

### BLE protocol

1. The sender subscribes to the **status** characteristic. This resets the receiver.
2. It writes one byte stream to the **data** characteristic, with a reply per write: `BTS1`, name length (2 bytes), file size (4), SHA-256 (32), name, content. Numbers are big endian.
3. The receiver notifies a status code (1 byte) and byte count (4 bytes).

| Code | Meaning |
|---|---|
| 1 | Saved and verified |
| 2 | Checksum mismatch |
| 3 | Bad header |
| 4 | Too large |
| 5 | Save failed |

If you change UUIDs or limits, change both `protocol.py` and `Receiver.swift`.

## Running the tests

No Bluetooth hardware is needed.

```bash
pip install pytest bumble
python3 -m pytest -q tests/test_ble.py tests/test_ble_virtual_radio.py
BTSEND_FAKE_BUS=1 dbus-run-session -- python3 -m pytest -q tests/test_opp.py
```

The last command must run inside `dbus-run-session`, which keeps the fake service off your desktop bus. Results at build time: 17 BLE tests and 5 OPP tests passed.

## About BitChat

[BitChat](https://github.com/permissionlesstech/bitchat) was started by Jack Dorsey, a co-founder of Twitter. It is a BLE mesh messaging app, and its repository is released into the public domain.

**This project contains no BitChat code and does not talk to the BitChat app.** From its source as of commit `46b735a`:

- File payloads are capped at 1 MiB (512 KiB for images and voice notes).
- Its allowed types are images, audio, PDF and generic binary. There is no `text/plain` type, so a `.txt` would have to go as generic binary.
- Talking to it from Linux means implementing its mesh protocol, including packet formats and sender authentication, not just a file header.

That is much more work than a direct one-to-one transfer needs. It makes sense later if you want mesh relaying or BitChat compatibility. Useful starting points are `WHITEPAPER.md`, `bitchat/Protocols/BitchatFilePacket.swift` and `bitchat/Services/BLE/`.
