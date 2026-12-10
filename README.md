# FLEX+ EMS devices

Everything needed to connect a meter, a switch or a battery to the FLEX+ energy
management system (EMS) over MQTT: the protocol specification, device scripts and
configurations per brand, and tutorials.

FLEX+ reads a hub's meters, adds up quarter-hours, raises alarms, and asks flexible loads to
switch off for a while. A device joins by speaking the FLEX+ MQTT profile to FLEX+'s broker.
This repository holds that profile and what you need to build a device that speaks it.

## What is here

| Path | What it holds |
|---|---|
| [`spec/mqtt-profile.md`](spec/mqtt-profile.md) | The FLEX+ MQTT profile, version 1: meters, meters with one on/off switch, and storage devices such as batteries. Topics, every message, the relay rules, a battery's power setpoint and its ceilings, the fallback a device runs on its own, a worked exchange and a conformance checklist. Every device must serve the live view, readings every 2 seconds while someone watches in FLEX+; error reports (`device_error`) are optional. Start here. |

Device scripts and configurations (Shelly, ESPHome and others) and tutorials will follow, each
in a folder per brand.

## Getting a device's credentials

Each device connects with its own X.509 certificate. You get it from FLEX+, never from this
repository: no credentials, keys or certificates are ever committed here.
[`spec/mqtt-profile.md`](spec/mqtt-profile.md), "Receiving and keeping the bundle", says how a
vendor receives them and what to do with the private key.

## Versions

The profile is versioned. Every message a device sends carries `"v": 1` for version 1. A change
that a version 1 device would not understand gets a new version number; FLEX+ states which
versions it accepts.

## License

Copyright 2026 Resourcefully. Licensed under the Apache License, Version 2.0; see
[`LICENSE`](LICENSE).
