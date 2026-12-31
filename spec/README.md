# The FLEX+ MQTT profile, version 1: meters, switches and storage

> **Covers.** How a meter, with or without one on/off switch, and a storage device such as a battery connect to the FLEX+ energy management system (EMS) over MQTT: identity and connection, the two ways to issue a device's credentials and how the vendor keeps them, topics, every message in both directions with its fields, units, signs and timing, the channels of a meter that measures several circuits, the info message that names them, the live view every device serves on request, the error reports a device may send, the relay rules and their ceilings, a storage device's power setpoint and its ceilings, the fallback each device runs on its own, what it stores across a restart, worked exchanges and a conformance checklist.
> **For.** An engineer at a device vendor who builds such a device. Everything the device must do is in this specification; it needs no other FLEX+ document.

FLEX+ is an EMS for hubs: buildings and assets that share a grid connection. It reads their
meters, adds up quarter-hours, raises alarms, asks flexible loads to switch off for a while, and
asks batteries to charge or discharge at a set power for a while.
This profile is how a device that does not speak S2 (EN 50491-12-2) takes part. The device
connects out to FLEX+'s MQTT broker, AWS IoT Core, publishes its readings and its switch state
on fixed topics, publishes live readings on a third while someone watches, takes commands
on a fourth, and may say what it is on a fifth. The messages are modelled on S2's, so a vendor
that moves to S2 later changes the transport and keeps the meaning.

Version 1 covers three things a device can be: a meter; a meter with one on/off switch that
FLEX+ may put into a reduced position within rules the device enforces; and a storage device,
such as a battery, that meters its own power and that FLEX+ may give a timed power setpoint
within ceilings the device enforces. A switch without a meter is not a version 1 device, and
neither is a storage device with a switch. A meter may measure one connection, with or without
its three phases, or up to 16 separate circuits, which it reports as channels.

Most of this specification holds for every device. A section about the switch, the relay rules or a
reduction is about a meter, and [Storage devices](storage-devices.md#storage-devices) says what a storage device
does instead. The storage chapter changes nothing a meter does.

"Must" means FLEX+ does not work with a device that does otherwise. "Should" means FLEX+ works
without it, at a cost the sentence names. "May" leaves the choice to the vendor.

## Chapters

| Chapter | What it holds |
|---|---|
| [Common rules](common-rules.md) | What holds for every device: terms, identity and connection, receiving and keeping the bundle, topics, messages in general, telemetry and its channel form, the info message, the live view, the commands `heartbeat`, `config`, `watch` and `update`, state messages and their reasons, error reports, and how the profile maps onto S2 |
| [Meters and switches](meters-and-switches.md) | A meter, with or without one on/off switch: the relay rules and their ceilings, the commands `rules`, `reduce` and `release`, the fallback, a lost clock, start and stored settings, a meter without a switch, and two worked examples, one of a meter with channels |
| [Storage devices](storage-devices.md) | A battery or another storage device: storage telemetry, the commands `setpoint` and `stop`, the storage ceilings and fallback, a lost clock, start, and a worked example |
| [Conformance checklist](conformance-checklist.md) | Every must and should of the three chapters as a list to tick off |

A meter's vendor reads Common rules and Meters and switches. A storage device's vendor reads
Common rules and Storage devices. Both finish with the checklist.
