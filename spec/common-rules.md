# Common rules

> Part of [the FLEX+ MQTT profile, version 1](README.md). This chapter holds for every device: identity and connection, topics, telemetry and its channel form, the info message, the live view, the commands every device takes, firmware updates, state messages and error reports, and how the profile maps onto S2. The switch is in [Meters and switches](meters-and-switches.md), a battery in [Storage devices](storage-devices.md).

## Terms

| Term | Meaning |
|---|---|
| Meter | A device that is not a storage device, with or without a switch |
| Storage device | A device that stores electrical energy and meters its own power, a battery for example. FLEX+ registers it as a battery, never as a meter. It has no switch; see [Storage devices](storage-devices.md#storage-devices) |
| Thing name | The device's identity at FLEX+. The person who registers the device supplies it, typically the device's own id, and FLEX+ checks it: 1 to 128 characters from `A-Z a-z 0-9 : _ -`. It is the MQTT client id and the first level of every topic the device uses |
| Device clock | The device's own clock in whole unix seconds (UTC). Every time in a message the device sends is read from it |
| Synced | The device has set its clock from a time source (NTP, for example) since it started, and keeps it within a few seconds of UTC. A device that cannot tell is never synced |
| Reporting interval | Seconds between two telemetry reports, set by FLEX+ with a `config` command |
| Channel | One circuit of a meter that measures several, reported with its own counters and named by the device; see [Channels](#channels). A storage device has none |
| Channel key | The short name a channel has in every key that carries it, `c1` or `hp` for example; see [Channel keys](#channel-keys) |
| Reduced | The switch is in the position that takes the switched load off, because FLEX+ asked for it. Which electrical position that is (relay open or closed) depends on the wiring and is the vendor's to know. "Released" is the other position, the one the load runs in normally |
| Reduction | The time from the reduce that put the switch into reduced until it is released |
| Relay rules | Five whole numbers that bound what FLEX+ may do with the switch; see [Relay rules and ceilings](meters-and-switches.md#relay-rules-and-ceilings) |
| Setpoint | The power, in whole W, at which FLEX+ asks a storage device to charge (positive) or discharge (negative) until a time it names; see [`setpoint`](storage-devices.md#setpoint) |
| Own control | How a storage device runs without FLEX+: as its vendor or owner set it up, by its own self-consumption logic, its own schedule, or idle. A storage device is under its own control whenever it follows no setpoint |
| Command id | The `id` FLEX+ puts in a command so it can match the device's answer to it |
| Watch | The stretch of time in which the device publishes live messages, started and extended by `watch` commands; see [Live view](#live-view) |
| Whole number | A JSON number without a fractional part: `300` and `300.0` both are, `300.5` and `"300"` are not. A device accepts either form in a command. FLEX+ always sends the first |
| JSON integer | A JSON number written without a decimal point or exponent: `300`, never `300.0`. Where this specification asks for one, FLEX+ rejects or refuses the other forms; [JSON integers](#json-integers) lists those places |

## Identity and connection

FLEX+ issues the device's identity, not the vendor. For each device FLEX+ creates an AWS IoT
thing named with its thing name and an X.509 certificate, attached to the thing and to FLEX+'s
device policy. A person with owner rights in FLEX+ for the site the device goes to issues it, in
FLEX+'s app or through FLEX+'s API with their own token, when they register the device. FLEX+
staff can issue it too. The result is the device's bundle, these files:

| File | Content |
|---|---|
| `certificate.pem` | The device certificate, PEM |
| `private-key.pem` | The device's private key, PEM. With a certificate signing request (CSR), the key the device or the flashing machine made, which never leaves it. With a generated key, the key FLEX+ shows or returns once; nobody can show it again ([Receiving and keeping the bundle](#receiving-and-keeping-the-bundle)) |
| `AmazonRootCA1.pem` | Amazon Root CA 1, which signs the broker's server certificate |
| `thing.json` | `thing_name`, `environment`, `endpoint` (the broker host, `<id>-ats.iot.<region>.amazonaws.com`), `certificate_id`, and `topics` with the device's `telemetry`, `state`, `command` and `info` topics |

One identity is one device in one FLEX+ environment (a test bench, or production). A device
moved to another environment needs an identity issued in that environment, and a thing name
stays with the environment that first issued for it: FLEX+ refuses to issue for a thing name
that belongs to another environment. It also refuses one that still has an active certificate,
so a thing name never has two certificates a device could connect with. FLEX+ also reserves a
few thing names for its own MQTT clients and refuses those. Any of these refusals is answered by
registering the device under another thing name. Never put one identity on two devices: they
share one client id, and the broker keeps one connection per client id.

The device connects like this.

1. MQTT 3.1.1 over TLS to `endpoint` from `thing.json`, port 8883.
2. Mutual TLS: the device presents `certificate.pem` with `private-key.pem`, and checks the
   server certificate against `AmazonRootCA1.pem`. The TLS handshake sends `endpoint` as the
   server name (SNI).
3. MQTT client id equal to the thing name, exactly. IoT Core refuses any other client id for
   this certificate.
4. No username or password.
5. No Last Will. FLEX+ does not read one, and IoT Core checks a will against the device policy
   when the device connects.

When a second connection uses the same client id, IoT Core closes the first. When the device
loses its connection it reconnects on its own, and when it has reconnected it subscribes to its
command topic again, republishes its last state (see [State messages](#state-messages)) and
then, if it sends info messages, publishes its info ([The info message](#the-info-message)).

What the device policy allows, and what IoT Core does otherwise:

| The device | Allowed | Otherwise |
|---|---|---|
| Publishes | On topics under `<thing>/` only, and never on `<thing>/ems/cmd` | IoT Core disconnects the device |
| Publishes with the MQTT retain flag | On `<thing>/ems/state` only, so never on the info topic | IoT Core disconnects the device |
| Subscribes | To `<thing>/ems/cmd`, written out in full, with no wildcard | IoT Core refuses the subscription |

FLEX+ can deactivate a certificate: a person revokes the device's identity in FLEX+'s app, with
**Revoke identity** on the device's page. From then on IoT Core refuses the device's connection.
The device stays registered, with its readings and its links, and a new certificate brings it
back: **Issue identity** on the same page issues one for the same thing name, with a new bundle.
The device keeps its MQTT client id and its topics.

Until the device is registered in FLEX+, FLEX+ drops whatever it sends, an info message
included. A device may connect and publish before that; nothing is stored. Registering and
issuing are one step: on the **Devices** page of a project a person chooses **Add device** and
the device kind "FLEX+ MQTT device", which registers the device, issues its identity and sends
it a `config`. The device measures no asset yet. Linking is a second step: **Add sensor** on an
asset picks a registered device, or one channel of a meter that reports
[channels](#channels), and sets the silence alarm. A device with a switch is then linked as an
actuator, which sends it its `rules`. Typing a new thing name straight into the actuator dialog
registers a device of another kind, not a profile device, so the device is always registered
first.

## Receiving and keeping the bundle

Whoever holds a device's private key can connect as that device. FLEX+ therefore keeps no
private key, and sends no credentials by email. The person who issues the identity receives the
files in FLEX+'s app, as separate downloads or as one ZIP with the files at its root
(**Download all as ZIP**), or in the answer of FLEX+'s API, and passes on what the device needs.

There are two ways to issue an identity. Pick the one the firmware allows.

1. **Certificate signing request (preferred).** The device, or the machine that flashes it,
   makes its own private key and a CSR. Only the CSR goes to FLEX+, which returns the signed
   certificate. The key never leaves the place it was made. FLEX+ accepts one PEM
   `CERTIFICATE REQUEST` over an RSA key of at least 2048 bits, or an EC key on P-256 or P-384.
2. **Generated key.** For firmware that compiles its credentials in and cannot make a CSR, FLEX+
   has a key generated together with the certificate. The app shows it once and the API returns
   it once; FLEX+ keeps no copy, and neither does AWS. Close the dialog or drop the answer
   without saving it and the key is gone.

Either way the bundle is `certificate.pem`, `AmazonRootCA1.pem` and `thing.json`, plus
`private-key.pem`: the device's own key on the CSR path, the generated one on the other. On the
CSR path FLEX+ never had the key, so its downloads and its ZIP hold none. Over the API the same
content arrives as one JSON answer; write the files from it.

The vendor:

1. Puts one identity on one device. An identity is never installed on a second device, and
   never passed on for another one.
2. Installs the key on the device and keeps it off shared drives, repositories, tickets and
   chat.
3. Deletes every copy of a generated key once the device holds it.
4. Tells FLEX+ at once when a key is lost or may have leaked.

FLEX+ cannot send a key again: on the CSR path it never had it, and a generated key passed
through once. A lost key and a leaked key get the same answer, and so does a replaced
controller. The identity is revoked, so the old certificate can no longer connect, and issued
again on the same device in FLEX+, with a new CSR or a newly generated key. The new certificate
is for the same thing name, so the device keeps its MQTT client id, its topics, its readings and
its links, and only `certificate_id` differs in the new `thing.json`. The vendor installs the
new certificate and key and deletes every copy of the old key.

## Topics

| Topic | Direction | QoS | Retained | Content |
|---|---|---|---|---|
| `<thing>/ems/telemetry` | Device to FLEX+ | 1 | No | [Telemetry](#telemetry) |
| `<thing>/ems/state` | Device to FLEX+ | 1 | Yes | [State messages](#state-messages) |
| `<thing>/ems/info` | Device to FLEX+ | 1 | No | [The info message](#the-info-message), optional |
| `<thing>/ems/live` | Device to FLEX+ | 0 | No | [Live view](#live-view), only during a watch |
| `<thing>/ems/cmd` | FLEX+ to device | 1 | No | [Commands](#commands); the device subscribes at QoS 1 |

`<thing>` is the thing name. FLEX+ reads the telemetry, state and info topics always, and the
live topic only while someone has the device's live readings open. It reads no other device
topic: a message on any other topic under `<thing>/` is allowed by the policy and ignored.

## Messages in general

- Every message is one UTF-8 JSON object in one MQTT publish. No arrays, no batches.
- Key order does not matter, in either direction.
- Every message the device sends carries `"v": 1`, the profile version, as a JSON integer.
  FLEX+ rejects a message from a profile device whose `v` is missing or is anything but the
  integer `1` (`"1"`, `1.0` and `true` included).
- A device never sends the keys `thing`, `stream` or `received_at`. The broker adds them to
  each message on its way to FLEX+.
- Commands from FLEX+ carry no `v`. A device ignores any field in a command that this specification does
  not name for that command. FLEX+ may add such fields; a change a version 1 device cannot
  ignore gets a new version number.
- MQTT QoS 1 may deliver a message twice. Every command in this profile has the same effect
  when carried out twice, so a device need not remember command ids; it answers each copy. A
  second copy of a `watch` can move the watch's end later by the time between the two copies,
  which does no harm.

### JSON integers

Most numbers in this profile may be written either way. These may not: the device writes them
as JSON integers, because FLEX+ tells `1` from `1.0`.

| Value | What FLEX+ does with `1.0`, `3e2` and the like |
|---|---|
| `v`, in every message | Rejects the message |
| `ts` in a telemetry report | Rejects the report |
| `ts` in an info message | Rejects the message. The device sends an integer or `null` |
| Each of the five values in a `rules` answer's `rules` object | Records the rules command as refused and the rules as not applied, as for rules that differ from those sent |
| `ts` in a state message | Accepts it unchecked. The device still sends an integer or `null` |
| `setpoint_w` in a storage device's state message | Accepts it unchecked. The device still sends an integer or `null` |
| `ts` in a live message | Shows it unchecked. The device still sends an integer |

Every number FLEX+ puts in a command is a JSON integer: `report_interval_seconds`, the five
rules, `until`, the setpoint's `power_w`, the heartbeat's `ts` and the watch's `seconds`. A device still accepts a whole
number written as `300.0` there, so a JSON library that turns every number into a float does no
harm on the way in. It does harm on the way out, in the places above.

## Telemetry

Every device publishes one report on `<thing>/ems/telemetry` per reporting interval. A storage
device sends the keys below and the storage keys of [Storage telemetry](storage-devices.md#storage-telemetry).
A meter that measures several circuits sends the channel form of [Channels](#channels) instead
of the keys below.
Power is measured from the grid's side with consumption positive: import (energy flowing into
the site or load from the grid) is positive, export is negative. For a storage device, charging
is import and positive, discharging is export and negative. This is the sign the S2 standard
(EN 50491-12-2) gives power; the `s2-python` package's `PowerMeasurement` states no sign of its
own.

| Key | Type | Unit | Required | Meaning |
|---|---|---|---|---|
| `v` | integer | | yes | `1` |
| `ts` | integer | unix s | yes | The device clock when the counters were read: the multiple of the reporting interval the report is for |
| `energy_import_wh` | number | Wh | yes, never null | Cumulative energy imported over all phases |
| `energy_export_wh` | number | Wh | yes, never null | Cumulative energy exported over all phases |
| `power_w` | number or null | W | yes, null allowed | Average active power from the previous report to `ts` (below) |
| `energy_import_wh_l1`, `energy_import_wh_l2`, `energy_import_wh_l3` | number | Wh | no | Cumulative energy imported on the phase |
| `energy_export_wh_l1`, `energy_export_wh_l2`, `energy_export_wh_l3` | number | Wh | no | Cumulative energy exported on the phase |
| `power_w_l1`, `power_w_l2`, `power_w_l3` | number or null | W | no | `power_w` for the phase, from the phase's counters |

A device that sends `power_w_l<n>` sends `energy_import_wh_l<n>` and `energy_export_wh_l<n>` in
the same message, because the phase average is computed from them. The totals are the meter's
own over all phases; they need not equal the sum of the phase counters.

Values are JSON numbers, integer or decimal. A boolean or a string is not a number.

### The counters

`energy_import_wh` and `energy_export_wh` are counters: they only grow, from whatever value the
meter started at, and the device never resets them. They are what FLEX+ builds the hub's
quarter-hour totals and its capacity alarms from. A counter carries the energy across a lost
message: when one report goes missing, the next one's counters still include its energy, so a
gap costs resolution and never energy.

A device that cannot read its counters sends no report for that interval. It does not send null
counters.

### The averages

`power_w` is computed from the counters, so power and energy always agree:

```
power_w = (Δ energy_import_wh - Δ energy_export_wh) * 3600 / Δ ts
```

where each Δ is this report's value minus the previous report's, and Δ ts is in seconds. The
previous report is the last one the device took on its schedule, whether or not it reached the
broker. The device may round to 0.1 W, no coarser. A phase average uses the same formula with the
phase's counters.

An average is `null` when the device has nothing valid to count from:

1. In the first report after the device started.
2. In the first report after a `config` command that changed the reporting interval.
3. When the previous report's `ts` is not earlier than this one's, as after the clock stepped
   back.
4. When either of its two counters is lower than in the previous report, as after a meter
   replacement. A phase average is null only when its own phase counters went down.

Whatever the case, the next report counts from this one. The counters are sent as always.

### When the device reports

1. Reports go out only while the device clock is synced. Unsynced, the device sends nothing on
   this topic.
2. The device takes a report when its clock reaches a multiple of the reporting interval, and
   the report's `ts` is that multiple. A 300-second device reports at :00, :05, :10 past the hour; a
   60-second device on every minute. So every `ts` is divisible by the reporting interval.
3. The reporting interval is one of 60, 75, 90, 100, 150, 180, 225, 300, 450 or 900 seconds.
   These are the whole numbers of at least 60 that divide 900, so every quarter-hour boundary
   gets a report.
4. The device reports nothing until it holds a valid interval: one stored from an earlier
   `config` command, or a new one ([Start and stored settings](meters-and-switches.md#start-and-stored-settings)).
5. A report taken while the device is disconnected may be dropped, or may be sent after it
   reconnects, oldest first, each with its own `ts`. FLEX+ keeps the first value it receives for
   a `ts` and ignores a second one with the same `ts`.
6. When the device passes several report times without taking a report, because it was busy
   or its clock stepped forward, it takes one report, for the latest of them, and none for the
   others. Counters cannot be read after the fact, so a report for a time the device did not
   read them at would be invented. The averages of that report count from the previous report,
   over the whole gap.

### Channels

A meter that measures several circuits, such as a board with one current clamp per circuit,
reports each circuit as a channel. Its report then has the channel form: per channel the three
keys below, and besides `v` and `ts` nothing else.

| Key | Type | Unit | Required | Meaning |
|---|---|---|---|---|
| `v` | integer | | yes | `1` |
| `ts` | integer | unix s | yes | As in any report |
| `energy_import_wh_<key>` | number | Wh | per channel in the report, never null | Cumulative energy imported on the channel |
| `energy_export_wh_<key>` | number | Wh | per channel in the report, never null | Cumulative energy exported on the channel |
| `power_w_<key>` | number or null | W | per channel in the report, null allowed | Average active power on the channel from the previous report to `ts` |

```json
{"v":1,"ts":1796634300,
 "energy_import_wh_c1":491120.0,"energy_export_wh_c1":0,"power_w_c1":263.0,
 "energy_import_wh_c2":123090.0,"energy_export_wh_c2":0,"power_w_c2":55.0}
```

1. **One form per report.** A channel report carries no totals (`energy_import_wh`,
   `energy_export_wh`, `power_w` without a suffix) and no phase keys. The device cannot know
   which circuit lies inside which, so it adds nothing up. A channel has no phases of its own.
2. **All three keys per channel.** A channel in a report carries its two counters and its
   average. The counters follow [The counters](#the-counters), each channel's on its own: they
   only grow, are never reset and are never `null`. The average follows
   [The averages](#the-averages), computed from that channel's counters and `null` in the same
   four cases. It is also `null` when the previous report left the channel out.
3. **A channel that cannot be read is left out.** Its three keys are missing from that report,
   and the other channels are reported as usual. When no channel can be read, the device sends
   no report for that interval.
4. **Declared first.** The device names every channel it reports in its info message
   ([The info message](#the-info-message)): the channels FLEX+ knows are exactly the
   `name_<key>` keys of the newest info it received. FLEX+ rejects a report that carries a
   channel that info does not name, whole.
5. **One report for all channels**, on the device's one reporting interval. State messages and
   commands do not change: a meter with channels still has at most one switch.
6. **Only a meter has channels.** A storage device never sends a channel key.

A meter uses one form. One that reported totals and moves to channels with new firmware keeps
its earlier readings in FLEX+ under the device as a whole; its channels start empty, and an
asset the device measured is linked to one of its channels from then on.

#### Channel keys

A channel key is 1 to 8 characters, lower-case letters `a` to `z` and digits, starting with a
letter: `c1`, `c2`, `hp`. It is never `l1`, `l2` or `l3`, which are the phase suffixes. A device
has at most 16 channels.

A key belongs to one circuit for the life of the device. FLEX+ keeps a channel's readings under
its key and cannot see a clamp move:

- a circuit that is renamed keeps its key, and its readings and links in FLEX+ with it;
- a clamp moved to another circuit gets a key the device has never used before;
- a key taken out of use is not given to another circuit later;
- the device keeps each channel's counters with the channel's key, across a restart and a
  firmware update, so a channel's counters never start again from a lower value.

### What FLEX+ does with a report

FLEX+ stores each value under its key, at the time `ts` names, not the time it arrived. It drops
a `null` value without storing it. It rejects the whole message, storing none of it, when:

- `v` is missing or is not the JSON integer `1`;
- `ts` is missing or not a JSON integer (`1796634000.0` is rejected);
- a value is neither a number nor `null` (`true` and `"2400"` are not numbers);
- a key is not in the table above and is not a channel's, such as a vendor's own field name or
  `online`. For a storage device the storage keys of
  [Storage telemetry](storage-devices.md#storage-telemetry) count as in the table, and for a
  meter they do not, so a meter's report carrying `soc_pct` is rejected;
- it comes from a storage device and breaks a rule of [Storage telemetry](storage-devices.md#storage-telemetry);
- `power_w`, `energy_import_wh` or `energy_export_wh` is missing;
- `energy_import_wh` or `energy_export_wh` is `null`;
- `power_w_l<n>` is present, even as `null`, while `energy_import_wh_l<n>` or
  `energy_export_wh_l<n>` is missing or `null`;
- `ts` lies in a month FLEX+ keeps no readings for, as when the device clock is years off.

A report is a channel report when at least one of its keys is `power_w`, `energy_import_wh` or
`energy_export_wh` followed by `_` and a [channel key](#channel-keys). FLEX+ rejects a channel
report whole, storing nothing for any channel, for `v`, `ts`, a value that is not a number or a
`ts` in a month it keeps no readings for, as above, and when:

- it comes from a device that is not registered as a meter, a storage device for example;
- it carries any key besides `v`, `ts` and channel keys: a total such as `energy_import_wh`, a
  phase key such as `power_w_l1`, a key whose suffix is not a channel key, or anything else;
- it carries a channel that the newest info FLEX+ received from the device does not name;
- a channel carries one or two of its three keys;
- a channel's counter is `null`.

Those are all of its checks. A phase counter without its phase power is accepted, and so is a
report whose averages disagree with its counters: FLEX+ does not recompute them. A channel left
out of a report is accepted too.

FLEX+ stores a channel's values as the readings of that channel, which a person links to an
asset as they would a meter. A channel report gives the device as a whole no readings.

FLEX+ derives whether the device is online from the messages that arrive on its telemetry and
state topics; live messages and info messages do not count, and neither does a message FLEX+
rejects. It counts the device as online while one has arrived within two reporting intervals. A
channel is judged on its own: it counts as seen when a report carries it, so a channel left out
of the reports goes silent while its device stays online. No
device sends an `online` field, a storage device included; FLEX+ rejects a report that carries
one. The owner also sets a silence alarm when they link the device, or a channel, to an asset
in FLEX+'s app. It fires after the number of minutes they choose without a message. The alarm
starts with the link: a device that is registered and not yet linked has none.

## The info message

A device may tell FLEX+ what it is, and a meter with [channels](#channels) must name them this
way. It publishes one message on `<thing>/ems/info`, QoS 1, not retained. The message is
optional for a device without channels: one that never sends it conforms, and FLEX+ then shows
no model and no firmware version for it.

```json
{"v":1,"ts":1796634000,"model":"acme-em","fw":"1.4.2"}
{"v":1,"ts":1796634000,"model":"acme-ct","fw":"2.0.0","name_c1":"Heat pump","name_c2":"Car charger"}
```

| Key | Type | Required | Meaning |
|---|---|---|---|
| `v` | integer | yes | `1` |
| `ts` | integer or null | yes | The device clock when the message was made, as a JSON integer; `null` while the clock is not synced, as in a state message |
| `model` | string | no | What the device is, in the vendor's words: 1 to 32 characters, no control characters |
| `fw` | string | no | The firmware or script version it runs: 1 to 32 characters, no control characters |
| `name_<key>` | string | one per channel, from a meter with channels; never from any other device | What the channel `<key>` measures: 1 to 32 characters, no control characters. `<key>` is a [channel key](#channel-keys). At most 16 |

An info message carries no other key. It is flat like every other message: the channels are the
`name_<key>` keys themselves, not a list.

### When the device sends it

1. At start, after its start state messages.
2. After every reconnect, after the state it republishes.
3. Right after it answers a [`config`](#config) it carried out, also when the interval did not
   change. A refused `config` gets no info.
4. When its content changes: a channel added, removed or renamed, or new firmware.

Rule 3 is there because FLEX+ drops everything a device sends before it is registered, the info
included, and registering sends a `config`. The answer to that `config` is the first moment
FLEX+ listens. It also lets the owner ask for the info again from FLEX+'s app, with **Send
interval again** on the device's page, which sends a `config` with the interval the device
already has.

The info is not retained. FLEX+ takes each message as it is published and never reads a
retained copy, and the device policy does not allow the retain flag on this topic.

### What FLEX+ does with an info message

FLEX+ keeps the newest info per device, by the time the broker received it, and shows its
`model` and `fw` on the device's page. An info without `model` or `fw` leaves the one FLEX+
holds as it was. For a meter, each `name_<key>` FLEX+ has not seen becomes a channel, and a key
whose name changed is renamed; the channel keeps its readings and its links through a rename. A
channel the newest info no longer names keeps its readings and its links, and FLEX+ rejects
every report that still carries it. The device owns a channel's name: it is changed on the
device, not in FLEX+.

FLEX+ rejects the whole message, and keeps the info it had, when:

- `v` is missing or is not the JSON integer `1`;
- `ts` is missing, or is neither a JSON integer nor `null` (`"1796634000"`, `1796634000.5` and
  `true` are refused);
- it carries a key that is not in the table above;
- `model`, `fw` or a channel's name is not a string of 1 to 32 characters, or holds a control
  character such as a tab or a line break;
- a `name_<key>` has a `<key>` that is not a channel key: `name_C1`, `name_1a`, `name_l1` and a
  key of nine characters are refused;
- it names more than 16 channels;
- it names a channel and comes from a device that is not registered as a meter. A storage
  device may send `model` and `fw`.

An info message does not count toward online, and stores no reading.

The trap is a lost info. A channel report is rejected whole when it carries a channel the newest
info does not name, so a meter whose only info was sent before it was registered, or whose
newest info left out a channel it still reports, has every report rejected. Its channels then
show no readings in FLEX+ while the device itself still counts as online on its state
messages. Rule 3 above prevents the first case, and **Send interval again** repairs both.

## Live view

Every version 1 device must serve a live view. FLEX+ shows live readings for every device and
never polls one for them: they come only from the device, so a device without a live view
leaves that screen empty.

When a person opens a device's live readings in FLEX+'s app, FLEX+ sends the device a
[`watch`](#watch) and keeps renewing it while the readings stay open. During the watch the
device publishes what its meter reads at that moment, every 2 seconds. When the person closes
the view, FLEX+ stops renewing and the watch runs out on the device.

### When the device publishes

1. The device publishes live messages on `<thing>/ems/live`, QoS 0, not retained.
2. It publishes only during a watch: from the `watch` that started it until the device clock
   reaches the watch's end ([`watch`](#watch) says how the end is set). The first message comes
   within 2 seconds of that `watch`, the next ones 2 seconds apart.
3. A `watch` that arrives during a watch moves the end and nothing else: the messages stay on
   the 2-second schedule they are on, and the device does not start a second schedule.
4. When the device clock stops being synced, a running watch ends. The device publishes nothing
   about it. Once synced again it waits for a new `watch`.
5. A live message the device cannot publish, because it is disconnected, is dropped and never
   sent later. A reading is only worth showing while it is current.

### Live messages

```json
{"v": 1, "ts": 1796634992, "power_w": 1795.4}
```

| Key | Type | Unit | Required | Meaning |
|---|---|---|---|---|
| `v` | integer | | yes | `1` |
| `ts` | integer | unix s | yes | The device clock when the values were read, as a JSON integer |
| `power_w` | number | W | yes, never null | Active power now, over all phases |
| `power_w_l1`, `power_w_l2`, `power_w_l3` | number | W | no | Active power now, on the phase |
| `voltage_v_l1`, `voltage_v_l2`, `voltage_v_l3` | number | V | no | Voltage now, on the phase |
| `current_a_l1`, `current_a_l2`, `current_a_l3` | number | A | no | Current now, on the phase |
| `power_factor_l1`, `power_factor_l2`, `power_factor_l3` | number | | no | Power factor now, on the phase, unitless, signed as the meter signs it |

A live message carries no other key. Power has the sign of telemetry: consumption positive,
export negative ([Telemetry](#telemetry)). Every value is what the meter reads at `ts`, not an
average and not a counter, so a live message carries no energy. An optional key the device
cannot read at that moment is left out, never sent as `null`. A device that cannot read
`power_w` skips that message.

Only `power_w` is required, so a meter that reads nothing per phase can still comply. A device
sends the phase keys its meter can read.

A meter with [channels](#channels) sends the channel form instead:

```json
{"v": 1, "ts": 1796634992, "power_w_c1": 263.4, "power_w_c2": 55.1, "current_a_c1": 1.21, "current_a_c2": 0.26}
```

| Key | Type | Unit | Required | Meaning |
|---|---|---|---|---|
| `v` | integer | | yes | `1` |
| `ts` | integer | unix s | yes | As above |
| `power_w_<key>` | number | W | for at least one channel, never null | Active power now, on the channel |
| `voltage_v_<key>` | number | V | no | Voltage now, on the channel |
| `current_a_<key>` | number | A | no | Current now, on the channel |
| `power_factor_<key>` | number | | no | Power factor now, on the channel, unitless, signed as the meter signs it |

It carries no unsuffixed `power_w`, no phase key and no other key. A channel that sends a
voltage, current or power factor sends its `power_w_<key>` in the same message. A channel the
device cannot read at that moment is left out, and a message that would carry no channel's
power is skipped. One `watch` covers every channel, and the channels are those the device's
info names.

FLEX+ shows each live message to the person watching and stores none of it. A live message never
reaches the device's stored readings, its quarter-hour totals or its alarms.

## Commands

FLEX+ publishes commands on `<thing>/ems/cmd`, QoS 1, not retained. These nine are all of
them.

| Command | Exactly as FLEX+ sends it | Who gets it |
|---|---|---|
| `config` | `{"type":"config","id":"<id>","report_interval_seconds":<s>}` | Every device: when FLEX+ registers it, when its interval changes in the app, when a person sends it again in the app, when the device says `no_config`, and again under a new id when one goes unanswered |
| `rules` | `{"type":"rules","id":"<id>","max_reduce_minutes":<n>,"min_gap_minutes":<n>,"daily_cap_minutes":<n>,"heartbeat_timeout_minutes":<n>,"switch_id":<n>}` | A device linked in the app as an actuator: when it is linked, when its rules are saved, and again under a new id when one goes unanswered |
| `heartbeat` | `{"type":"heartbeat","ts":<unix s>}` | A linked device, right before every `reduce`, and every 60 seconds while its last state says `reduced: true` or a `reduce` or `release` to it is unanswered. A storage device, right before every `setpoint`, and every 60 seconds while a setpoint it accepted is open in FLEX+ or a `setpoint` or `stop` to it is unanswered |
| `reduce` | `{"type":"reduce","id":"<id>","until":<unix s>}` | A linked device, when a person asks for a reduction |
| `release` | `{"type":"release","id":"<id>"}` | A linked device, when a person asks to end one |
| `setpoint` | `{"type":"setpoint","id":"<id>","power_w":<W>,"until":<unix s>}` | A storage device, when a person starts a setpoint |
| `stop` | `{"type":"stop","id":"<id>"}` | A storage device, when a person stops one |
| `watch` | `{"type":"watch","seconds":<s>,"id":"<id>"}` | Every device, while a person has its live readings open in FLEX+'s app, renewed before the previous one runs out |
| `update` | `{"type":"update","id":"<id>","url":"<https url>","md5":"<32 hex digits>"}` | A device that takes firmware updates, when a person starts one for it. A device need not take them; see [`update`](#update) |

`<id>` is a UUID FLEX+ chooses per command. A `watch` carries a string FLEX+ builds around a
UUID, such as `live-9b2e4f6a-1c3d-4e5f-8a7b-6c5d4e3f2a1b`; the device treats every `id` as an
opaque string and echoes it as it came. `until` and the heartbeat's
`ts` are whole unix seconds on FLEX+'s clock. FLEX+ never sends a `reduce` for longer than the actuator's
`max_reduce_minutes`, but the device checks for itself. Likewise FLEX+ never sends a `setpoint`
above the maximum setpoint the battery was given in FLEX+ when it was linked to its asset, and the device still checks
its own maximum ([Storage ceilings](storage-devices.md#storage-ceilings)).

A device handles every message on `<thing>/ems/cmd` in this order.

1. When the message is not a JSON object: answer `bad_command`, without an `id`.
2. When it has an `id` that is not a string of at most 64 characters: answer `bad_command`,
   without an `id`.
3. Otherwise, by `type`, on a meter:
    - `heartbeat`, `config`, `rules`, `watch` and, on a device that takes updates, `update` are
      handled as below, with or without valid rules.
    - `reduce` and `release` are answered `no_rules` while the device holds no valid rules, and
      handled as below once it does.
    - Any other `type`, or none: answer `bad_command`. So a meter answers `setpoint` and `stop`
      with `bad_command`; FLEX+ sends them to storage devices only. A device that takes no
      updates answers `update` the same way.
4. Otherwise, by `type`, on a storage device:
    - `heartbeat`, `config`, `watch` and, on a device that takes updates, `update` are handled
      as below.
    - `setpoint` and `stop` are handled as [`setpoint`](storage-devices.md#setpoint) and [`stop`](storage-devices.md#stop) say.
    - `rules`, `reduce` and `release` are answered `no_switch`.
    - Any other `type`, or none: answer `bad_command`.

From step 3 on, every answer to a command that carried an `id` echoes that `id`; an answer to a
command without one has no `id`.

### `heartbeat`

- `ts` not a number: answer `bad_command`.
- Device clock not synced: ignore the heartbeat, no answer.
- Otherwise: the heartbeat time becomes the later of the one held and
  `min(ts, device clock now)`. A heartbeat therefore counts from its own `ts` and never from a
  time later than the device clock, so a late or replayed heartbeat buys nothing. No answer,
  also when the heartbeat carries an `id`. FLEX+ sends none, and an answer would be one state
  message a minute for nothing.

A device holds no heartbeat time when it starts. Until the first heartbeat arrives it refuses a
reduce, or a storage device a setpoint, with `no_heartbeat`. FLEX+ sends a heartbeat right
before every `reduce` and every `setpoint` for this reason.

### `config`

- `report_interval_seconds` missing, not a whole number, or not one of the ten allowed values:
  answer `bad_config`. Nothing changes.
- Otherwise: store the interval so it survives a restart, report from the next multiple of it
  on (with null averages when it changed), and answer `config`. The switch, or a storage
  device's setpoint, is not touched. A device that sends info messages publishes its info right
  after the answer, also when the interval is the one it already had
  ([When the device sends it](#when-the-device-sends-it)).

The commands `rules`, `reduce` and `release` are a meter's and are in
[Meters and switches](meters-and-switches.md).

### `watch`

The device checks, in this order, and answers the first refusal that applies, echoing the
command's `id`. Nothing changes on a refusal: a watch already running goes on to its own end.

| Order | Refused when | Answer |
|---|---|---|
| 1 | `seconds` is missing, or is not a whole number from 1 to 300 | `bad_command` |
| 2 | The device clock is not synced | `time_not_synced` |

When neither applies, the new end is the device clock now plus `seconds`. With no watch running,
a watch starts and runs to that end. With one running, its end becomes the later of the end it
has and the new one, so a short `watch` never cuts a longer one short. The device sends no state
message for a valid `watch`, also when it carries an `id`; the live messages are the answer.
[Live view](#live-view) says what the device publishes during the watch.

A `watch` changes nothing about the switch, the rules, a setpoint or the heartbeat, and a device
that holds no rules or no interval serves it all the same.

### `update`

Optional. With an `update`, FLEX+ tells a device to fetch new firmware from an address and to
install it. A device that takes no updates answers `bad_command`, as for any `type` it does not
know, and FLEX+ then sends it no other.

- `url` is where the firmware is, as a string of at most 512 characters that starts with
  `https://`. The address may redirect. It is for this device alone and holds for a short time:
  a firmware may carry the device's private key, so it is never at a public address.
- `md5` is the MD5 of the firmware file, as 32 hexadecimal digits in lower case. It guards
  against a broken download. That the firmware is FLEX+'s to send rests on the broker, which
  lets only FLEX+ publish on `<thing>/ems/cmd`, and on the TLS of the address.

The device checks, in this order, and answers the first refusal that applies, echoing the
command's `id`. Nothing changes on a refusal.

| Order | Refused when | Answer |
|---|---|---|
| 1 | The command has no `id`; `url` is missing, is not a string, does not start with `https://` or is longer than 512 characters; or `md5` is missing or is not 32 hexadecimal digits in lower case | `bad_update` |
| 2 | The switch is reduced, a storage device follows a setpoint, or an earlier update is still being fetched | `busy` |

When neither applies, the device answers `update` at once, and only then fetches the firmware.
While it fetches and installs, it may stop reporting and answering for a few minutes. What
follows is one of two state messages, each with the `id` of the `update` command:

- **`updated`**, from the new firmware. The device restarted into it, connected to the broker
  and published its start states as after any start ([Start and stored
  settings](meters-and-switches.md#start-and-stored-settings)); `updated` follows them, and the
  info message, with the new `fw` if the device sends one, follows `updated`.
- **`update_failed`**, from the firmware the device had. The download failed, its MD5 was
  another, the device could not install it, or the new firmware did not get as far as the
  broker. The device goes on, or is back, on the firmware it had. When it restarted on the way,
  `update_failed` follows its start states.

Rules for the device:

1. It keeps the firmware it had until the new one has connected to the broker. A new firmware
   that has not connected within 10 minutes of its start gives way to the old one, which then
   says `update_failed`. This is a must: a device that cannot return is lost to FLEX+ when an
   update carries a wrong network password or a wrong certificate.
2. An update changes nothing the device stores: the reporting interval, the rules, the
   counters, a day's reduced seconds and the end of the last reduction stay as they were, so a
   counter never starts again from a lower value.
3. It holds the `id` of the update across its restarts, until it has said `updated` or
   `update_failed`. A device that lost power while fetching says `update_failed` after its
   start states.
4. An `update` whose answer was `update` and that arrives again, as QoS 1 allows, is answered
   `busy` while the first is being fetched.

## State messages

The device publishes its state on `<thing>/ems/state`, QoS 1, retained, whenever it changes and
as the answer to every command except a valid `heartbeat` or a valid `watch`.

A meter's state, and a storage device's:

```json
{"v": 1, "reduced": false, "reason": "boot", "ts": 1796633862}
{"v": 1, "setpoint_w": null, "reason": "boot", "ts": 1796633862}
```

| Key | Type | Always | Meaning |
|---|---|---|---|
| `v` | integer | yes | `1` |
| `reduced` | boolean | yes, from a meter; never from a storage device | Whether the switch is reduced now, after whatever the message reports. Always `false` on a device without a switch |
| `setpoint_w` | integer or null | yes, from a storage device; never from a meter | The setpoint the device follows now, after whatever the message reports, in W as a JSON integer, signed as `power_w` (charging positive). `null` while the device is under its own control. It stays the setpoint while the device holds 0 W at a state-of-charge limit ([Storage ceilings](storage-devices.md#storage-ceilings)) |
| `reason` | string | yes | Why this message was sent; one of the reasons below |
| `ts` | integer or null | yes | The device clock when the message was made; `null` while the clock is not synced |
| `id` | string | no | The `id` of the command answered. Only in an answer to a command that carried one |
| `rules` | object | with `rules` only, so never from a storage device | The five rules in force, as `{"max_reduce_minutes":30,"min_gap_minutes":15,"daily_cap_minutes":240,"heartbeat_timeout_minutes":3,"switch_id":0}` |
| `field` | string | with `rules_above_ceiling`, and with `bad_command` for a rules command | The rule that failed |
| `where` | string | no, and only with `device_error` | Where in the device the error happened, at most 80 characters |
| `error` | string | no, and only with `device_error` | What went wrong, at most 80 characters |

A state message carries no other key.

### Reasons

A device sends the reasons its kind sends, in the "Sent by" column, and no other. FLEX+ checks a
state message's reason against the reasons of the kind the device is registered as, and rejects
one that kind does not send. A meter's reasons are the ones version 1 has always had.

| Reason | Sent by | When | `id` | Ends the open setpoint |
|---|---|---|---|---|
| `boot` | Every device | A meter: it started, released the switch, and holds valid rules. A storage device: it started, under its own control | never | Yes |
| `no_rules` | Meter | The device started without valid rules; or it answers a `reduce` or `release` while it holds none | at start never; as an answer, the command's | No |
| `no_config` | Every device | The device started without a valid reporting interval, so it reports nothing until a `config` arrives | never | No |
| `config` | Every device | A `config` was carried out | the command's | No |
| `bad_config` | Every device | A `config` was refused | the command's | No |
| `rules` | Meter | A `rules` was carried out; carries `rules` | the command's | No |
| `rules_above_ceiling` | Meter | A `rules` was refused for a value outside its range; carries `field` | the command's | No |
| `reduce` | Meter | A `reduce` was carried out | the command's | No |
| `release` | Meter | A `release` was carried out | the command's | No |
| `setpoint` | Storage device | A `setpoint` was carried out; the device follows it now | the command's | No |
| `stop` | Storage device | A `stop` was carried out: the device is under its own control, also when it followed no setpoint before | the command's | Yes |
| `bad_until`, `no_heartbeat` | Every device | A `reduce` or a `setpoint` was refused | the command's | No; a running setpoint goes on |
| `min_gap` | Meter | A `reduce` was refused | the command's | No |
| `setpoint_above_ceiling` | Storage device | A `setpoint` was refused because `power_w` is beyond the device's own maximum ([Storage ceilings](storage-devices.md#storage-ceilings)) | the command's | No; a running setpoint goes on |
| `max_duration`, `daily_cap` | Meter | Answering a `reduce`: refused. Sent on its own: the device released on that rule | as an answer, the command's; on its own, never | No |
| `time_not_synced` | Every device | Answering a `reduce`, a `setpoint` or a `watch`: refused. Sent on its own: a meter released because its clock lost sync while reduced, or a storage device returned to its own control because its clock lost sync while it followed a setpoint | as an answer, the command's; on its own, never | On its own, yes; as an answer, no |
| `until_passed`, `heartbeat_timeout` | Every device | A meter released on that rule, or a storage device returned to its own control on it | never | Yes |
| `switch_off` | Meter | The switch left reduced without the device asking, by a local button or the vendor's own app for example | never | No |
| `local_override` | Storage device | The device left a setpoint for its own control without FLEX+ asking, by the vendor's own app or a local control for example | never | Yes |
| `no_switch` | Storage device | It answers a `rules`, `reduce` or `release`: it has no switch | the command's | No |
| `update` | Every device that takes updates | An `update` was accepted: the device fetches the firmware now | the command's | No |
| `bad_update`, `busy` | Every device that takes updates | An `update` was refused | the command's | No |
| `updated` | Every device that takes updates | The device runs the firmware of an `update`, and is connected again | the `update` command's | No; the start state before it did |
| `update_failed` | Every device that takes updates | An `update` did not end in new firmware; the device runs the firmware it had | the `update` command's | No |
| `bad_command` | Every device | The message was not a command, or a command was malformed (see [Commands](#commands)), a `watch` with a bad `seconds` included | the command's, except for steps 1 and 2 of the handling order | No |
| `device_error` | Every device | Optional; see [Error reports](#error-reports). The device caught an error and carried on | never | No |

How FLEX+ reads them:

- `config`, `rules`, `reduce`, `release`, `setpoint` and `stop` with an `id` mark that command
  carried out. The reason must match the command's `type`. A `rules` answer marks the rules
  applied only when its `rules` object holds the values FLEX+ sent. A carried-out `stop` ends
  the setpoint FLEX+ has open for the device.
- `update` with an `id` marks that `update` command accepted, and FLEX+ then waits for
  `updated` or `update_failed` with the same `id`: the first marks the update carried out, the
  second marks it failed. FLEX+ waits 30 minutes for either, and records an update without one
  as unconfirmed. It sends an `update` once and never again by itself.
- Every refusal reason with an `id` marks that command refused, with the reason. FLEX+ keeps no
  record of `watch` commands, so a refused `watch` is only logged.
- `boot`, `until_passed`, `max_duration`, `daily_cap`, `heartbeat_timeout`, `time_not_synced`
  and `switch_off` without an `id` end the reduction FLEX+ has open for the device, with that
  reason.
- `boot`, `until_passed`, `heartbeat_timeout`, `time_not_synced` and `local_override` without
  an `id` end the setpoint FLEX+ has open for a storage device, with that reason.
- `device_error` is shown in FLEX+'s app with its `where` and `error`. It changes nothing else:
  it ends no reduction or setpoint and answers no command.
- An answer to a command FLEX+ has already settled changes nothing, so a repeated answer is
  harmless.

FLEX+ rejects a state message, and keeps nothing of it, not even as the device's last state,
when:

- `v` is missing or is not the JSON integer `1`;
- `reason` is missing, not a string, or not one of the reasons above that the device's kind
  sends, as `setpoint` from a meter or `switch_off` from a storage device;
- `id` is present and neither a string nor `null`. An `"id": null` counts as no `id`;
- it carries an `id` with `boot`, `no_config`, `until_passed`, `heartbeat_timeout`,
  `switch_off`, `local_override` or `device_error`: those are never answers;
- it answers a command with `config`, `rules`, `reduce`, `release`, `setpoint`, `stop` or
  `update` and that is not the command's `type`, as `release` for a `reduce` or `stop` for a
  `setpoint`;
- it is an `updated` or an `update_failed` without an `id`;
- it answers a `rules` command with `reason` `rules` and no `rules` object;
- it is a `device_error` whose `where` or `error` is present and is not a string (`null`
  included), or is longer than 80 characters.

Those are all of its checks. FLEX+ does not check `reduced`, `setpoint_w`, `ts` or extra keys
when a state message arrives; the table above still binds the device. An `id` that matches no command FLEX+
is waiting on is logged and otherwise ignored.

FLEX+ waits 60 seconds for an answer. A command left unanswered longer is recorded as
unacknowledged. An unanswered `config` or `rules` goes out again under a new id, three attempts
in all, at least 60 seconds apart; a `reduce`, `release`, `setpoint` or `stop` is never sent
again. A device answers at once.

A device that starts without a valid interval says `no_config`. FLEX+ answers that with a new
`config` carrying the interval it holds for the device, which gets the same three attempts. It
sends at most one such answer in 15 minutes.

When the device reconnects to the broker, it publishes its last state again, retained, as it
was. A state it could not publish while disconnected is published then, so FLEX+ learns of a
release, or a return to own control, the device made during an outage. This is a must: without
it FLEX+ keeps a reduction or a setpoint open that the device has ended. The last state is the last one other than a `device_error`: an error
report says what happened once, and is never the state a reconnect republishes. A device that
sends info messages publishes its info after the republished state
([When the device sends it](#when-the-device-sends-it)).

### Error reports

A device may tell FLEX+ about an error it caught and carried on from, such as a part of its
firmware that failed and was restarted. It does so with a state message whose reason is
`device_error`, sent on its own and never with an `id`:

```json
{"v": 1, "reduced": false, "reason": "device_error", "ts": 1796635200, "where": "metering", "error": "counter read timed out"}
```

- `reduced` is the switch's position as the device holds it, and a storage device's
  `setpoint_w` the setpoint it holds; the error report does not change either.
- `ts` is the device clock as in any state message, `null` while unsynced.
- `where` and `error` are both optional. Each is a string of at most 80 characters, in words the
  vendor chooses: `where` names the part of the device, `error` what went wrong. FLEX+ shows
  them as sent.
- The device sends at most one `device_error` in any 60 seconds and drops the errors between,
  so a fault that repeats every second does not flood the state topic.

The reason is optional: a device that never sends it conforms. One that sends it gives the
owner something to act on in FLEX+'s app, where otherwise a fault shows only as gaps or odd
values.

## How the profile maps onto S2

The names below are the `message_type` strings and field names of the FlexiblePower Alliance's
`s2-python` package, release 0.11.2. Its Python classes drop the dot: `OMBC.Instruction` is the
class `OMBCInstruction`, `OMBC.Status` is `OMBCStatus`, `OMBC.SystemDescription` is
`OMBCSystemDescription`. In S2 terms FLEX+ is the customer energy manager (CEM) and the device
the resource manager (RM). A switch maps onto OMBC, operation mode based control, with two
operation modes: released and reduced. A storage device maps onto FRBC, fill rate based
control, with the state of charge as its fill level; `FRBC.Instruction` is the class
`FRBCInstruction`.

| Profile | Modelled on | Where the profile differs |
|---|---|---|
| Telemetry | `PowerMeasurement`: `measurement_timestamp`, and `values` as `PowerValue`s with `commodity_quantity` `ELECTRIC.POWER.L1` to `L3` for the phases | S2 measures power at an instant. The profile's power is the average over the interval, and the profile carries energy counters, which no S2 message has. Reports come on a fixed clock, not on change. A meter's channels have no S2 counterpart: a `PowerMeasurement` is one resource's power, and S2 names phases, not circuits, so each channel would be a `PowerMeasurement` of a resource manager of its own |
| `reduce`, `release` | `OMBC.Instruction`, whose `operation_mode_id` names the reduced or the released mode | The profile carries out a command at once; S2 has an `execution_time`. A `reduce` carries an end, `until`, where an S2 instruction has a start and no end. S2 also requires `operation_mode_factor` and `abnormal_condition` on every instruction; with two on/off modes the profile needs neither |
| `reduced` in a state message | `OMBC.Status`, `active_operation_mode_id` | Two modes only, as a boolean |
| A state message answering a command | `ReceptionStatus` (`subject_message_id`, `status`) and `InstructionStatusUpdate` (`instruction_id`, `status_type`) | One message does the work of both. A refusal names its cause in `reason`, where S2 has a `status` from `ReceptionStatusValues`, such as `INVALID_CONTENT`, and an optional `diagnostic_label`. The `id` plays the part of `subject_message_id` and `instruction_id` |
| A release on a rule, or a storage device's return to own control on a rule (no `id`) | No S2 message | The nearest is `InstructionStatusUpdate` with `status_type` `SUCCEEDED` (`until_passed`) or `ABORTED` (the others), but S2 requires its `instruction_id`, and a release or return the device makes on its own answers no command. FLEX+ ends the device's open reduction or setpoint instead |
| `rules` | The timers and transitions of `OMBC.SystemDescription` | Reversed. In S2 the RM tells the CEM its constraints; here FLEX+ sends the rules and the device checks them against its own ceilings |
| `setpoint` | `FRBC.Instruction` (`id`, `actuator_id`, `operation_mode`, `operation_mode_factor`, `execution_time`), with an operation mode whose power the factor sets within its range | The profile carries out a setpoint at once, where S2 has an `execution_time`, and carries an end, `until`, where S2 has none. One signed power in W does the work of a mode and its factor. FLEX+ sends no operation modes, fill-level ranges or `FRBC.SystemDescription`: the device holds its own power maximums and state-of-charge limits |
| `stop` | `SelectControlType` with `control_type` `NO_SELECTION`, which hands the RM back its own control | The profile's `stop` ends the setpoint and keeps the device under the profile, ready for the next one |
| `setpoint_w` in a state message | `FRBC.ActuatorStatus` (`active_operation_mode_id`, `operation_mode_factor`), with `FRBC.StorageStatus` for the fill level it leads to | One signed power in W in place of a mode and its factor; `null` for own control |
| `soc_pct`, `capacity_wh`, `stored_energy_wh` in telemetry | `FRBC.StorageStatus`, `present_fill_level`, for `soc_pct`; `PowerMeasurement` for `power_w` | In S2 the RM sends `FRBC.StorageStatus` when it chooses; the profile sends the fill level in every report, in percent. S2 has no field for the capacity or the stored energy in Wh, nor for the energy counters |
| `heartbeat` and fallback rule 4, storage fallback rule 2 | No S2 message. S2 relies on the connection, and FLEX+ requires an S2 RM to return to its own control when the connection drops | The profile makes the link's loss explicit, in minutes the device enforces |
| `config` | No S2 message | |
| `watch` and live messages | No S2 message | S2 has no way for the CEM to ask for readings at a set rate for a while. The nearest is `PowerMeasurement`, which an RM sends when it chooses. Live values are instantaneous, as S2's power is |
| `device_error` | No S2 message | The nearest is the `diagnostic_label` of a `ReceptionStatus`, but that answers a message the device received, and an error report answers none |
| `v` | `Handshake`, `supported_protocol_versions` | Per message, not per session |
| The thing name and certificate | `ResourceManagerDetails` (`resource_id`) | Identity is the certificate FLEX+ issued, not something the device declares |
| `model` and `fw` in the info message | `ResourceManagerDetails` (`model`, `firmware_version`) | The nearest the profile has to a details message. It is optional and carries only these two and the channel names: no `manufacturer`, no roles and no control types, since the kind of device is set when it is registered in FLEX+ |
