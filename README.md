# FLEX+ EMS devices

Everything needed to connect a meter, a switch or a battery to the FLEX+ energy management
system (EMS): the FLEX+ MQTT profile, the device scripts per brand, and the manuals to install
them.

FLEX+ reads a hub's meters, adds up quarter-hours, raises alarms, asks flexible loads to switch
off for a while, and asks batteries to charge or discharge. A device takes part by speaking the
FLEX+ MQTT profile to FLEX+'s broker. FLEX+ only ever receives profile messages, each marked
`"v": 1`. A device that already has an API of its own gets a script here that sits between
that API and the profile, so a new brand means a new script in this repository and no change
in FLEX+.

## Supported devices

| Device | What FLEX+ gets | How | Manual |
|---|---|---|---|
| Shelly Pro 3EM, with or without its Switch add-on | A three-phase meter, and one on/off switch with the add-on | Two scripts that run on the meter itself | [devices/shelly/pro-3em](devices/shelly/pro-3em/README.md) |
| Shelly Pro EM-50, and Shellys that are a switch with a meter, such as the Plus 1PM and Plus 2PM | A meter with a channel per input or per switch, each linked to its own asset, and one on/off switch | The same two scripts | [devices/shelly/pro-3em](devices/shelly/pro-3em/README.md#other-shellys) |
| An ESP32 with up to six CT clamps, on ESPHome, with or without a relay | A meter with the clamps as the phases of one connection, or with each clamp as a channel of its own, and one on/off switch with the relay | An ESPHome configuration flashed onto the board | [devices/esphome/ct-clamp](devices/esphome/ct-clamp/README.md) |
| Any device built to the profile | A meter, a meter with one switch, or a battery | The vendor's own firmware | [spec](spec/README.md) |

More brands will follow, each in a folder of its own under `devices/`.

## The steps, in order

1. **Read what your device has to do.** For a supported device, open its manual in the table
   above. For a device of your own, read [the profile](spec/README.md).
2. **[Check your device locally](docs/check-your-device.md)** against a broker on your own
   computer, before it goes anywhere near FLEX+. FLEX+ has no test environment for outside
   devices, so this is where mistakes are cheap.
3. **[Register it in FLEX+](docs/register-in-flexplus.md).** You add the device on the
   project's Devices page with **Add device**, and download its certificate bundle. Linking it
   to the asset it measures is a step of its own, after it reports.
4. **[Connect it to FLEX+](docs/connect-to-flexplus.md)** with that bundle: the broker
   endpoint, the TLS settings, the client id and the topics.
5. **[Check it works](docs/check-it-works.md)** in the FLEX+ app, on the device's page: Last
   seen, the live view, and what the common failures look like. Then
   [link it](docs/register-in-flexplus.md#3-link-the-device-to-its-asset), or each of its
   channels, to the asset it measures.

**For an ESP32 with CT clamps, the quick route is the [setup wizard](wizard/README.md)**: a page in
your browser that does steps 2 to 4 with you, from the board plugged in over USB to FLEX+.
[Its manual](devices/esphome/ct-clamp/README.md) walks through the same steps by hand.

**For a Shelly, the wizard is the quick route too**: it takes a Shelly fresh from its box, on its
own hotspot, to FLEX+. [The Shelly's manual](devices/shelly/pro-3em/README.md) walks through steps
3 to 5 by hand, with the meter's own settings.

## What is here

| Path | What it holds |
|---|---|
| `docs/` | The four guides of the steps above: [check your device](docs/check-your-device.md), [register in FLEX+](docs/register-in-flexplus.md), [connect to FLEX+](docs/connect-to-flexplus.md) and [check it works](docs/check-it-works.md). They hold for every device |
| `devices/` | One folder per brand and model, with the manual and the scripts that go on the device: [Shelly Pro 3EM and other Shellys](devices/shelly/pro-3em/README.md), [ESP32 CT clamp sensor](devices/esphome/ct-clamp/README.md) |
| [`spec/`](spec/README.md) | The FLEX+ MQTT profile, version 1, in chapters: [common rules](spec/common-rules.md), [meters and switches](spec/meters-and-switches.md), [storage devices](spec/storage-devices.md) and a [conformance checklist](spec/conformance-checklist.md) |
| [`wizard/`](wizard/README.md) | The setup wizard for the ESP32 and for a Shelly, a page in your browser |
| `tools/` | Scripts for the maintainers of this repository: [`check-shelly-scripts.sh`](tools/check-shelly-scripts.sh) keeps the Shelly scripts equal to their source, [`build-site.sh`](tools/build-site.sh) builds the documentation site, [`firmware_manifest.py`](tools/firmware_manifest.py) makes the [firmware version manifest](#firmware-releases) |

## Firmware releases

The firmware in this repository that takes the profile's
[`update` command](spec/common-rules.md#update) is released under a version, and the latest
release of each is published in one small file, the firmware version manifest:

    https://resourcefully-dev.github.io/flexplus-ems-devices/firmware.json

```json
{"v":1,"models":{"esp32-ct":{"fw":"2.1.0","released":"2026-12-31"}},"scripts":{"flexplus-meter":{"version":"1.0.0","released":"2027-01-15"}}}
```

| Key | Meaning |
|---|---|
| `v` | The version of this format, `1`. A change that breaks a reader raises it; a new key does not |
| `models` | One entry per model with a release. The key is the `model` of the firmware's [info message](spec/common-rules.md#the-info-message), byte for byte |
| `fw` | The latest released version of that model: the `fw` of its info message, byte for byte |
| `released` | The day that release was tagged, in UTC, as `YYYY-MM-DD`. A script's entry has one too |
| `scripts` | One entry per Shelly script with a release. The key is the script's name on the device, `flexplus-meter` or `flexplus-watchdog` |
| `version` | The latest released version of that script |

FLEX+ reads it to tell an owner that a device runs an older firmware than the latest release.
The file is public, needs no credentials, and its address does not change. It holds model
names, versions and dates only: no firmware and no address of one, because a device's firmware
has its private key and its Wi-Fi password compiled in and is built per device, by its owner.

| Model | Device | Where its version is |
|---|---|---|
| `esp32-ct` | [ESP32 CT clamp sensor](devices/esphome/ct-clamp/README.md) | `FIRMWARE_VERSION` in [`flexplus_profile.h`](devices/esphome/ct-clamp/flexplus_profile.h) |

A model that takes no updates has no entry under `models`: no Shelly has one. What runs on a
Shelly is Shelly's own firmware, and its info message carries that firmware's version, which is
not released here.

### The Shelly scripts

The [Shelly scripts](devices/shelly/pro-3em/README.md) are written and tested in the FLEX+
repository and copied here byte for byte. A script says its version in one line of its own:

```js
let SCRIPT_VERSION = "1.0.0";
```

The line is written in FLEX+, in that exact form, and raised there with every change to the
script. Here a script follows the same rules as a firmware, below: it is released by a tag,
`flexplus-meter-v1.0.0` for one, each script under its own. A script changed in FLEX+ has
reached this repository and its owners once the manifest names its new version. A script
without the line has no version and no release.

### The rules

The tests of every pull request check these with `tools/firmware_manifest.py check`:

- **A version is `MAJOR.MINOR.PATCH`**, three numbers in digits without leading zeros and
  without a suffix, so two versions are ordered by comparing the numbers from the left: `2.10.0`
  is later than `2.9.0`.
- **The version is written once**, in the source: where a firmware takes its `fw` from, and in
  a script's `SCRIPT_VERSION` line. The manifest is not a file in this repository: it is made from the release tags when
  the site is built, and each tag is checked against the source at its own commit.
- **A release is the git tag `<name>-v<version>`** on a commit of main, where the name is the
  firmware's model or the script's name: `esp32-ct-v2.1.0` for one. The manifest holds, per
  name, the highest version with a tag. A commit to main does not
  change it, so it never names a version before that version can be built.
- **Two different firmwares, or scripts, never share a version.** Once a version is released, a
  change to the firmware's files, or to the script, without a higher version fails the tests:
  so does a copy of a script that FLEX+ changed without raising its version. A device that says the
  manifest's `fw` therefore runs the released firmware, and one that says a lower one runs an
  older firmware.

To release a firmware or a script:

1. Raise its version in a pull request, with the change or after it, and merge it. For a
   script that is the pull request with the copy from FLEX+, which brings the new version.
2. Tag the merge on main and push the tag:

    ```sh
    git tag -a esp32-ct-v2.1.0 -m "ESP32 CT clamp firmware 2.1.0" origin/main
    git push origin esp32-ct-v2.1.0
    ```

The tag starts the [Firmware release](https://github.com/resourcefully-dev/flexplus-ems-devices/blob/main/.github/workflows/release.yml) workflow. It fails when the
tag is not the version in the source at that commit or the commit is not on main, and the
manifest then stays as it was; delete the tag and tag again. When it passes, the site is
published again and the manifest names the new version a minute or two later.

## The documentation site

These pages are also published as a site with a sidebar and search, built from the same files.
To build it on your own computer:

```sh
pip install -r tools/site-requirements.txt
tools/build-site.sh serve
```

`tools/build-site.sh` without `serve` builds it once into `.site/` and fails on a broken link.
Every pull request runs that build.

## Credentials never live here

Each device connects with its own certificate and private key. You get them from FLEX+ when
you register the device, never from this repository: no credentials, keys or certificates are
ever committed here. [Register in FLEX+](docs/register-in-flexplus.md#keep-the-key-safe) says
how to keep a key safe and what to do when one is lost: the device gets a new certificate and
keeps its device id.

## Versions

The profile is versioned. Every message a device sends carries `"v": 1` for version 1. A change
that a version 1 device would not understand gets a new version number; FLEX+ states which
versions it accepts.

## License

Copyright 2026 Resourcefully. Licensed under the Apache License, Version 2.0; see
[`LICENSE`](LICENSE).
