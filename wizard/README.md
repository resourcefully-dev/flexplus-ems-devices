# The setup wizard

A page in your browser that takes a device to a meter that reports to FLEX+: an ESP32 board with
CT clamps, plugged in over USB, or a Shelly fresh from its box. It asks for what it needs, sets the
device up, tests it and connects it to FLEX+. You type no commands and edit no files.

For the [ESP32 CT clamp sensor](../devices/esphome/ct-clamp/README.md) it does steps 2 to 6 of its
manual. Wire the clamps first, as step 1 of the manual says.

For a Shelly it does everything after the wiring: see [A Shelly](#a-shelly) below.

## What you need

- A Mac or a Linux computer with Python 3.9 or later. Windows is not tested.
- The [Mosquitto](https://mosquitto.org/) broker and clients, and `openssl`. For an ESP32 also
  [ESPHome](https://esphome.io/guides/installing_esphome/) 2026.3 or later. On a Mac:
  `brew install esphome mosquitto`. The wizard checks for each, and shows how to install what is
  missing.
- For an ESP32, the board and a USB cable. For a Shelly, Wi-Fi on this computer.
- The Wi-Fi name and password, and for the last step an owner of the FLEX+ workspace.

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
| `--demo` | Plays every step with a made-up board, Shelly, broker and FLEX+. Nothing is flashed or sent, and nothing is kept. `openssl` is the only program it needs |
| `--demo-missing TOOL` | With `--demo`: as if this program is not installed |

## What each step does

These are the steps for an ESP32. [A Shelly](#a-shelly) has the same six, with its own content.

1. **Device type.** The ESP32 with CT clamps, or a Shelly.
2. **Connect the board.** Reads the chip and the MAC address over USB, and suggests a device id
   that is different for every board. Then it makes the device's folder.
3. **Electrical data.** The mains voltage, what the clamps are on, the clamps with their pins and
   the names of their circuits, and the relay if there is one. See
   [Phases or circuits](#phases-or-circuits).
4. **Network and passwords.** One or two Wi-Fi networks, the password of the board's hotspot, and
   the options for Home Assistant and for updates over Wi-Fi.
5. **Check.** Checks the configuration, starts a broker on your computer and flashes the board.
   You see every message the board sends, checked against [the profile](../spec/README.md) as
   FLEX+ checks it: what FLEX+ would reject gets a cross here, an unknown key, a channel the
   board's info message does not declare and a missing info message included. The wizard plays
   FLEX+'s part: it sets the interval, asks for the live view and, with a relay, sends a
   reduction. You can go on without passing.
6. **Connect to FLEX+.** You choose where the board's private key is made. On your computer
   (recommended), the wizard makes it with a signing request for you to
   [register the board](../docs/register-in-flexplus.md): on the project's **Devices** page, with
   **Add device**. In FLEX+, the key comes in the bundle. Either way you download the bundle from
   FLEX+ and add it to the wizard. It checks the bundle, tries it from your computer, flashes the
   board with it, and follows the board's log until it has told FLEX+ that it started. The board
   forgets the interval and the rules of the test of step 5 at that moment, and asks FLEX+ for
   its registered interval by itself.

Afterwards, [check that it works](../docs/check-it-works.md) on the device's page in FLEX+, and
link the device, or each of its channels, to the asset it measures: on the asset, **Add
sensor**. The alarm for a silent device starts with that link, not with the registration.

### Phases or circuits

In step 3 you say what the clamps are on:

- **The phases of one connection.** One to three clamps. FLEX+ shows one meter, with a total and
  L1 to L3. The circuit names are for the board's log and Home Assistant only.
- **A circuit each.** One to six clamps. FLEX+ shows each clamp as a
  [channel](../spec/common-rules.md#channels) with the name you give it, 1 to 32 characters, and
  each channel can be linked to another asset.

A channel belongs to one circuit for as long as the board lives, and FLEX+ knows it by its key.
The wizard gives the keys, `c1`, `c2` and so on, and keeps them in `wizard.json`. When you change
a clamp's name later, the wizard asks what the clamp is on now:

- **The same circuit as before** is a rename. The channel keeps its key and its readings, and
  FLEX+ shows the new name once the board has sent it.
- **Another circuit than before** gives the clamp a key the board never had. In FLEX+ a new
  channel appears, which starts empty and has to be linked to its asset. The old channel keeps
  the readings it has.

A key is never used twice: the key of a clamp that moved or was taken away is remembered as
retired. Changing a board from phases to a circuit each is described under
[From phases to channels](../devices/esphome/ct-clamp/README.md#from-phases-to-channels).

### A new identity for a device that has one

When the identity of a device was revoked in FLEX+, when its key was lost, or when the bundle
leaked, the device keeps its device id. In FLEX+, open the device on the **Devices** page and
choose **Issue identity** (after **Revoke identity**, if the old certificate is still active).
Then, in step 6 of the wizard:

1. With the key made on your computer, paste the same signing request again. To replace the key
   as well, choose **Make another key** first and paste the new request.
2. Add the new bundle in part 2. It replaces the old one in the device's folder.
3. Try it, and connect the device again: the board is flashed with the new certificate, and a
   Shelly gets it over Wi-Fi.

Nothing else changes: the device, its readings and its links in FLEX+ stay as they are.

To put new firmware on a board, after a calibration or with a newer copy of this repository,
flash it again: in step 5 while it is on your test broker, in step 6 once it is connected to
FLEX+. A board flashed with **Updates over Wi-Fi** on needs no cable for that: at **Port of the
board**, choose **Over Wi-Fi**. The board has to be on, and on the same network as your computer.
Over Wi-Fi step 6 ends with the flashing, without following the board's log, so see in FLEX+
that the board comes back online. The log itself comes over Wi-Fi only with the Home Assistant
option on.

A board that is installed somewhere else fetches its firmware itself. In step 6, **Build the
update** builds the firmware from the device's folder as it is now and flashes nothing. It
keeps the file in the folder's `update/`, and shows its MD5 and the profile's
[`update` command](../spec/common-rules.md#update) to send the board. The file holds the board's
private key and its Wi-Fi password, so it goes to an HTTPS address for that board alone; see
[Update a board that is installed](../devices/esphome/ct-clamp/README.md#update-a-board-that-is-installed).
The board has to run firmware 2.1.0 or later, so one flashed before then needs one more flash
over USB or Wi-Fi.

The readings depend on your clamps. To
[calibrate them](../devices/esphome/ct-clamp/README.md#calibrate-the-clamps), edit
`packages/ct-clamp.yaml` in the device's folder and flash again. The wizard never changes your
calibration. It does write `flexplus-ct.yaml` again, and brings `flexplus_profile.h` and
`flexplus_update.h` up to date with your copy of this repository, so leave those three to the
wizard.

A folder made before boards could report channels is brought up to date the first time you
check or flash it: the wizard adds what the new `flexplus_profile.h` needs to
`packages/ct-clamp.yaml`, `flexplus-profile.yaml` and the two `connect-` files, and leaves the
rest of them, your calibration included, as it is. Such a board goes on reporting phases until
you choose otherwise in step 3. If the wizard cannot change one of these files because it was
rewritten by hand, it says which, and changes none.

## A Shelly

The wizard sets up a Shelly of the second generation or later that has a power meter and runs
scripts: a Pro 3EM, a Pro EM-50, a Plus 1PM or a Plus 2PM. The Shelly keeps its own firmware.
The wizard changes its settings over the Shelly's own API, and installs the two scripts of
[devices/shelly](../devices/shelly/pro-3em/README.md), which find out by themselves what the
Shelly measures.

1. **Device type.** A Shelly.
2. **Find the Shelly.** Wire it, power it, and join its hotspot with this computer: a new Shelly
   opens one named after its model, without a password. The wizard finds it there and shows its
   model, its device id, its firmware and what it measures. A Shelly that is on your network
   already is found by its address instead. FLEX+ will know the Shelly by its own device id.
3. **Channels and switches.** A Pro 3EM measures the three phases of one connection, which FLEX+
   shows as L1 to L3 with their total. Any other Shelly measures circuits of their own, so each
   of its meter channels or switches becomes a channel in FLEX+, which can be the meter of its
   own asset. You say what each one measures; the Shelly keeps the names and tells them to
   FLEX+. The wizard does not ask which switch FLEX+ may switch: you choose that in FLEX+. A
   Shelly whose relay carries the load it measures, a 1PM or a 2PM, is on in normal operation,
   and FLEX+ switches it off to reduce.
4. **Network and password.** The Wi-Fi the Shelly has to join, and a password for the Shelly's own
   page. The password is optional: without one, anyone on the Shelly's network can change it and
   read its key. The wizard gives the Shelly what you filled in, switches Shelly Cloud, Bluetooth and the hotspot off,
   finds the Shelly on the network, and updates a firmware older than 1.4.2. With the hotspot gone
   your computer returns to its own network by itself.
5. **Check.** Starts a broker on your computer, names the channels, installs the scripts, points
   the Shelly at that broker and restarts it. Then the same tests as for the ESP32. With a
   relay, they really switch it; on a Shelly with several switches you choose which one the
   test uses.
6. **Connect to FLEX+.** The key, the registration and the bundle are as for the ESP32. The wizard
   then puts the certificate and the key on the Shelly, points it at FLEX+'s broker, removes what
   the test left on it, restarts it and waits until it is connected.

In FLEX+, register a Shelly on the **Devices** page with the device kind **FLEX+ MQTT device**,
as step 6 says: that is the kind FLEX+ takes channels from. Its channels show on the device's
page once it has connected, and each is linked to its asset from there or with **Add sensor**. FLEX+ steers one switch of a device for now, the one whose switch id you
give when you link the switch to an asset.

What the wizard does not do:

- **The Switch add-on of a Pro 3EM.** Enable it first, as
  [step 4 of the manual](../devices/shelly/pro-3em/README.md#4-enable-the-switch-add-on) says.
- **A Shelly set up as a cover**, for a roller shutter. Set its device profile to Switch in its own
  page first.
- **The wall switch of a 1PM or a 2PM.** A button wired to the Shelly's input still switches its
  relay. FLEX+ only counts a reduction it asked for.
- **A password the Shelly has already.** The wizard uses it, and does not change it.

The Shelly's folder holds `wizard.json`, `bundle/` and `secrets.json`, with the Wi-Fi password and
the Shelly's own.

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
| The Shelly is not found on its hotspot | This computer has to be on the Shelly's hotspot, a Wi-Fi network named after its model. A Shelly that was set up before has none: fill in its address, or hold its reset button for 10 seconds to start over |
| The Shelly did not get onto the network | Check the name and the password. A Shelly uses 2.4 GHz networks only. Its hotspot is still on, so save step 4 again |
| The Shelly does not answer any more | Its network gave it another address. Fill that in at "Address of the Shelly"; your router lists it under a name that starts with `shelly` |
| The board is not found | Try another USB cable, since some only charge. Install the driver for the board's USB chip, CP210x or CH340. Close any other program that uses the port |
| Flashing over Wi-Fi fails | The board has to be on, and on the same network as this computer. The password for updates has to be the one the board was last flashed with. Otherwise plug the board in and choose its USB port |
| "This page has no access to the wizard" | The wizard was started again. Use the address it printed last |
| Port 1883 is taken | Another broker runs on this computer. The message names it. If Homebrew started it: `brew services stop mosquitto` |
| The board is flashed and no message arrives | Choose "Show the board's log". The board and the computer have to be on the same network, and the computer's firewall has to let `mosquitto` in. Check the address of step 5 |
| Step 5 says no info message followed the answer | The device runs firmware or a script from before channels. Flash the board again, or set the Shelly up again, with a current copy of this repository |
| The try of step 6 says the broker refused the device | The device id is another one than the bundle's, or the identity was revoked: see [A new identity for a device that has one](#a-new-identity-for-a-device-that-has-one) |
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
| `shelly.py` | A Shelly: its API, what it measures, and the steps that set it up |
| `broker.py` | The local broker, the message checks and FLEX+'s part |
| `bundle.py` | The key, the signing request and the bundle |
| `demo.py` | The made-up board, Shelly and broker of `--demo`, which the tests use as well |
| `static/` | The page |

Run the tests with:

```sh
python3 -m unittest discover wizard/tests
```

With `esphome` installed they also check every configuration the wizard can write, which takes
about a minute.
