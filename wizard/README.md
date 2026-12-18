# The setup wizard

A page in your browser that takes an ESP32 board with CT clamps from plugged in over USB to a
meter that reports to FLEX+. It asks for what it needs, writes the board's configuration, flashes
the board, tests it and connects it to FLEX+. You type no commands and edit no files.

It is the quick route for the [ESP32 CT clamp sensor](../devices/esphome/ct-clamp/README.md), and
does steps 2 to 6 of its manual. Wire the clamps first, as step 1 of the manual says. The Shelly
Pro 3EM is not in the wizard yet: follow [its manual](../devices/shelly/pro-3em/README.md).

## What you need

- A Mac or a Linux computer with Python 3.9 or later. Windows is not tested.
- [ESPHome](https://esphome.io/guides/installing_esphome/) 2026.3 or later, the
  [Mosquitto](https://mosquitto.org/) broker and clients, and `openssl`. On a Mac:
  `brew install esphome mosquitto`. The wizard checks for each, and shows how to install what is
  missing.
- The board and a USB cable, the Wi-Fi name and password, and for the last step an owner of the
  FLEX+ workspace.

## Start it

```sh
git clone https://github.com/resourcefully-dev/flexplus-ems-devices.git
cd flexplus-ems-devices
python3 wizard/wizard.py
```

The page opens by itself. Keep the terminal open while you work, and stop the wizard there with
Ctrl-C. You can stop at any step: the next time, Start lists the device and carries on.

| Option | What it does |
|---|---|
| `--workspace FOLDER` | Keeps the devices in another folder than `~/flexplus-devices` |
| `--port PORT` | Serves the page on this port, instead of any free one |
| `--no-browser` | Only prints the page's address |
| `--demo` | Plays every step with a made-up board, broker and FLEX+. Nothing is flashed or sent, and nothing is kept. `openssl` is the only program it needs |
| `--demo-missing TOOL` | With `--demo`: as if this program is not installed |

## What each step does

1. **Device type.** The ESP32 with CT clamps.
2. **Connect the board.** Reads the chip and the MAC address over USB, and suggests a device id
   that is different for every board. Then it makes the device's folder.
3. **Electrical data.** The mains voltage, the clamps with their pins and the names of their
   circuits, and the relay if there is one. FLEX+ shows the clamps as L1 to L3. The circuit names
   are for the board's log and Home Assistant.
4. **Network and passwords.** One or two Wi-Fi networks, the password of the board's hotspot, and
   the options for Home Assistant and for updates over Wi-Fi.
5. **Check.** Checks the configuration, starts a broker on your computer and flashes the board.
   You see every message the board sends, checked against the basics of
   [the profile](../spec/README.md), and the wizard plays FLEX+'s part: it sets the interval, asks
   for the live view and, with a relay, sends a reduction. You can go on without passing.
6. **Connect to FLEX+.** You choose where the board's private key is made. On your computer
   (recommended), the wizard makes it with a signing request for you to
   [register the board](../docs/register-in-flexplus.md). In FLEX+, the key comes in the bundle.
   Either way you download the bundle from FLEX+ and add it to the wizard. It checks the bundle,
   tries it from your computer, flashes the board with it, and follows the board's log until it
   has told FLEX+ that it started.

Afterwards, [check that it works](../docs/check-it-works.md) in FLEX+.

The readings depend on your clamps. To
[calibrate them](../devices/esphome/ct-clamp/README.md#calibrate-the-clamps), edit
`packages/ct-clamp.yaml` in the device's folder and flash again. The wizard never changes that
file. It does write `flexplus-ct.yaml` again, and brings `flexplus_profile.h` up to date with your
copy of this repository, so leave those two to the wizard.

## Where your data is

Each device has a folder, `~/flexplus-devices/<device id>/`. It is an ordinary ESPHome folder, so
you can go on by hand in it with the commands of the manual.

| File | What it holds |
|---|---|
| `flexplus-ct.yaml`, `packages/`, `flexplus_profile.h` | The board's configuration |
| `secrets.yaml` | The passwords and, after step 6, the board's certificate and private key |
| `bundle/` | The private key, the signing request and the files FLEX+ gave you |
| `wizard.json` | Your choices and how far you got. No password and no key |
| `.esphome/` | ESPHome's build folder. The firmware in it holds the passwords and the key |

**Keep this folder private.** Keep it off shared drives and out of every repository.

- The page is served to your own computer only, and works only at the address the wizard opened.
- Passwords you saved and the private key are never sent back to the page. A saved password shows
  as "Saved", and an empty field keeps it.
- The private key is made on your computer. Only the signing request goes to FLEX+, and you are the
  one who sends it.
- The broker of step 5 has no password. Use it on a network you trust. It stops when the board is
  connected to FLEX+, and when you stop the wizard.

## When something is wrong

| What you see | What to do |
|---|---|
| The board is not found | Try another USB cable, since some only charge. Install the driver for the board's USB chip, CP210x or CH340. Close any other program that uses the port |
| "This page has no access to the wizard" | The wizard was started again. Use the address it printed last |
| Port 1883 is taken | Another broker runs on this computer. The message names it. If Homebrew started it: `brew services stop mosquitto` |
| The board is flashed and no message arrives | Choose "Show the board's log". The board and the computer have to be on the same network, and the computer's firewall has to let `mosquitto` in. Check the address of step 5 |
| A test of step 5 gets a cross | The page says why. A late report often means that the board's clock is not set: it needs a time server, so a network with internet |
| The board does not answer a reduction with `reduce` | The page shows the reason. `min_gap` means that the last one ended less than five minutes ago |

For anything on the board itself, see
[the manual](../devices/esphome/ct-clamp/README.md#when-something-is-wrong).

## For maintainers

The wizard uses Python's standard library only, and the page loads nothing from the internet. It
reads the board and writes the bundle with the scripts in `devices/esphome/ct-clamp/`, and copies
the board's files from there, so there is one copy of each.

| File | What it does |
|---|---|
| `wizard.py` | Starts everything, and stops it |
| `server.py` | The page, its API and the order of the steps |
| `jobs.py` | Runs commands, and takes secrets out of their output |
| `workspace.py` | The device folders and `wizard.json` |
| `esp32_ct.py` | The ESP32 with CT clamps: its checks, its YAML and its secrets |
| `broker.py` | The local broker, the message checks and FLEX+'s part |
| `bundle.py` | The key, the signing request and the bundle |
| `demo.py` | The made-up board and broker of `--demo`, which the tests use as well |
| `static/` | The page |

Run the tests with:

```sh
python3 -m unittest discover wizard/tests
```

With `esphome` installed they also check every configuration the wizard can write, which takes
about a minute.
