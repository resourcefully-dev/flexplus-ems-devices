# The FLEX+ MQTT profile, version 1: meters, switches and storage

> **Covers.** How a meter, with or without one on/off switch, and a storage device such as a battery connect to the FLEX+ energy management system (EMS) over MQTT: identity and connection, the two ways to issue a device's credentials and how the vendor keeps them, topics, every message in both directions with its fields, units, signs and timing, the live view every device serves on request, the error reports a device may send, the relay rules and their ceilings, a storage device's power setpoint and its ceilings, the fallback each device runs on its own, what it stores across a restart, worked exchanges and a conformance checklist.
> **For.** An engineer at a device vendor who builds such a device. Everything the device must do is in this file; it needs no other FLEX+ document.

FLEX+ is an EMS for hubs: buildings and assets that share a grid connection. It reads their
meters, adds up quarter-hours, raises alarms, asks flexible loads to switch off for a while, and
asks batteries to charge or discharge at a set power for a while.
This profile is how a device that does not speak S2 (EN 50491-12-2) takes part. The device
connects out to FLEX+'s MQTT broker, AWS IoT Core, publishes its readings and its switch state
on fixed topics, publishes live readings on a third while someone watches, and takes commands
on a fourth. The messages are modelled on S2's, so a vendor
that moves to S2 later changes the transport and keeps the meaning.

Version 1 covers three things a device can be: a meter; a meter with one on/off switch that
FLEX+ may put into a reduced position within rules the device enforces; and a storage device,
such as a battery, that meters its own power and that FLEX+ may give a timed power setpoint
within ceilings the device enforces. A switch without a meter is not a version 1 device, and
neither is a storage device with a switch.

Most of this file holds for every device. A section about the switch, the relay rules or a
reduction is about a meter, and [Storage devices](#storage-devices) says what a storage device
does instead. The storage chapter changes nothing a meter does.

"Must" means FLEX+ does not work with a device that does otherwise. "Should" means FLEX+ works
without it, at a cost the sentence names. "May" leaves the choice to the vendor.

## Terms

| Term | Meaning |
|---|---|
| Meter | A device that is not a storage device, with or without a switch |
| Storage device | A device that stores electrical energy and meters its own power, a battery for example. FLEX+ registers it as a battery, never as a meter. It has no switch; see [Storage devices](#storage-devices) |
| Thing name | The device's identity at FLEX+. The person who registers the device supplies it, typically the device's own id, and FLEX+ checks it: 1 to 128 characters from `A-Z a-z 0-9 : _ -`. It is the MQTT client id and the first level of every topic the device uses |
| Device clock | The device's own clock in whole unix seconds (UTC). Every time in a message the device sends is read from it |
| Synced | The device has set its clock from a time source (NTP, for example) since it started, and keeps it within a few seconds of UTC. A device that cannot tell is never synced |
| Reporting interval | Seconds between two telemetry reports, set by FLEX+ with a `config` command |
| Reduced | The switch is in the position that takes the switched load off, because FLEX+ asked for it. Which electrical position that is (relay open or closed) depends on the wiring and is the vendor's to know. "Released" is the other position, the one the load runs in normally |
| Reduction | The time from the reduce that put the switch into reduced until it is released |
| Relay rules | Five whole numbers that bound what FLEX+ may do with the switch; see [Relay rules and ceilings](#relay-rules-and-ceilings) |
| Setpoint | The power, in whole W, at which FLEX+ asks a storage device to charge (positive) or discharge (negative) until a time it names; see [`setpoint`](#setpoint) |
| Own control | How a storage device runs without FLEX+: as its vendor or owner set it up, by its own self-consumption logic, its own schedule, or idle. A storage device is under its own control whenever it follows no setpoint |
| Command id | The `id` FLEX+ puts in a command so it can match the device's answer to it |
| Watch | The stretch of time in which the device publishes live messages, started and extended by `watch` commands; see [Live view](#live-view) |
| Whole number | A JSON number without a fractional part: `300` and `300.0` both are, `300.5` and `"300"` are not. A device accepts either form in a command. FLEX+ always sends the first |
| JSON integer | A JSON number written without a decimal point or exponent: `300`, never `300.0`. Where this file asks for one, FLEX+ rejects or refuses the other forms; [JSON integers](#json-integers) lists those places |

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
| `thing.json` | `thing_name`, `environment`, `endpoint` (the broker host, `<id>-ats.iot.<region>.amazonaws.com`), `certificate_id`, and `topics` with the device's `telemetry`, `state` and `command` topics |

One identity is one device in one FLEX+ environment (a test bench, or production). A device
moved to another environment needs an identity issued in that environment. Never put one
identity on two devices: they share one client id, and the broker keeps one connection per
client id.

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
command topic again and republishes its last state (see [State messages](#state-messages)).

What the device policy allows, and what IoT Core does otherwise:

| The device | Allowed | Otherwise |
|---|---|---|
| Publishes | On topics under `<thing>/` only, and never on `<thing>/ems/cmd` | IoT Core disconnects the device |
| Publishes with the MQTT retain flag | On `<thing>/ems/state` only | IoT Core disconnects the device |
| Subscribes | To `<thing>/ems/cmd`, written out in full, with no wildcard | IoT Core refuses the subscription |

FLEX+ can deactivate a certificate. From then on IoT Core refuses the device's connection, and
only a new identity brings it back.

Until the device is registered in FLEX+, FLEX+ drops whatever it sends. A device may connect and
publish before that; nothing is stored. Registering and issuing are one step: a person adds the
device as a sensor of the kind "FLEX+ MQTT device", which registers it, issues its identity and
sends it a `config`. A device with a switch is then linked as an actuator, which sends it its
`rules`. Typing a new thing name straight into the actuator dialog registers a device of another
kind, not a profile device, so the sensor always comes first.

## Receiving and keeping the bundle

Whoever holds a device's private key can connect as that device. FLEX+ therefore keeps no
private key, and sends no credentials by email. The person who issues the identity receives the
files in FLEX+'s app, as downloads, or in the answer of FLEX+'s API, and passes on what the
device needs.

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
`private-key.pem`: the device's own key on the CSR path, the generated one on the other. Over
the API the same content arrives as one JSON answer; write the files from it.

The vendor:

1. Puts one identity on one device. An identity is never installed on a second device, and
   never passed on for another one.
2. Installs the key on the device and keeps it off shared drives, repositories, tickets and
   chat.
3. Deletes every copy of a generated key once the device holds it.
4. Tells FLEX+ at once when a key is lost or may have leaked.

FLEX+ cannot send a key again: on the CSR path it never had it, and a generated key passed
through once. A lost key and a leaked key get the same answer. FLEX+ deactivates the
certificate, so the device can no longer connect, and issues a new identity. The new identity
has a new thing name, which is a new MQTT client id and topic prefix for the device;
`thing_name` in its `thing.json` holds it. The vendor deletes every copy of the old key.

## Topics

| Topic | Direction | QoS | Retained | Content |
|---|---|---|---|---|
| `<thing>/ems/telemetry` | Device to FLEX+ | 1 | No | [Telemetry](#telemetry) |
| `<thing>/ems/state` | Device to FLEX+ | 1 | Yes | [State messages](#state-messages) |
| `<thing>/ems/live` | Device to FLEX+ | 0 | No | [Live view](#live-view), only during a watch |
| `<thing>/ems/cmd` | FLEX+ to device | 1 | No | [Commands](#commands); the device subscribes at QoS 1 |

`<thing>` is the thing name. FLEX+ reads these three device topics and nothing else: a message
on any other topic under `<thing>/` is allowed by the policy and ignored. It reads the live
topic only while someone has the device's live readings open.

## Messages in general

- Every message is one UTF-8 JSON object in one MQTT publish. No arrays, no batches.
- Key order does not matter, in either direction.
- Every message the device sends carries `"v": 1`, the profile version, as a JSON integer.
  FLEX+ rejects a message from a profile device whose `v` is missing or is anything but the
  integer `1` (`"1"`, `1.0` and `true` included).
- A device never sends the keys `thing`, `stream` or `received_at`. The broker adds them to
  each message on its way to FLEX+.
- Commands from FLEX+ carry no `v`. A device ignores any field in a command that this file does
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
device sends the keys below and the storage keys of [Storage telemetry](#storage-telemetry).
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
   `config` command, or a new one ([Start and stored settings](#start-and-stored-settings)).
5. A report taken while the device is disconnected may be dropped, or may be sent after it
   reconnects, oldest first, each with its own `ts`. FLEX+ keeps the first value it receives for
   a `ts` and ignores a second one with the same `ts`.
6. When the device passes several report times without taking a report, because it was busy
   or its clock stepped forward, it takes one report, for the latest of them, and none for the
   others. Counters cannot be read after the fact, so a report for a time the device did not
   read them at would be invented. The averages of that report count from the previous report,
   over the whole gap.

### What FLEX+ does with a report

FLEX+ stores each value under its key, at the time `ts` names, not the time it arrived. It drops
a `null` value without storing it. It rejects the whole message, storing none of it, when:

- `v` is missing or is not the JSON integer `1`;
- `ts` is missing or not a JSON integer (`1796634000.0` is rejected);
- a value is neither a number nor `null` (`true` and `"2400"` are not numbers);
- a key is not in the table above, such as a vendor's own field name or `online`. For a
  storage device the storage keys of [Storage telemetry](#storage-telemetry) count as in the
  table, and for a meter they do not, so a meter's report carrying `soc_pct` is rejected;
- it comes from a storage device and breaks a rule of [Storage telemetry](#storage-telemetry);
- `power_w`, `energy_import_wh` or `energy_export_wh` is missing;
- `energy_import_wh` or `energy_export_wh` is `null`;
- `power_w_l<n>` is present, even as `null`, while `energy_import_wh_l<n>` or
  `energy_export_wh_l<n>` is missing or `null`;
- `ts` lies in a month FLEX+ keeps no readings for, as when the device clock is years off.

Those are all of its checks. A phase counter without its phase power is accepted, and so is a
report whose averages disagree with its counters: FLEX+ does not recompute them.

FLEX+ derives whether the device is online from the messages that arrive on its telemetry and
state topics; live messages do not count. It counts the device as online while one has arrived
within two reporting intervals. No
device sends an `online` field, a storage device included; FLEX+ rejects a report that carries
one. The owner can also set a silence alarm in FLEX+'s app,
which fires after the number of minutes they choose without a message.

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

FLEX+ shows each live message to the person watching and stores none of it. A live message never
reaches the device's stored readings, its quarter-hour totals or its alarms.

## Commands

FLEX+ publishes commands on `<thing>/ems/cmd`, QoS 1, not retained. These eight are all of
them.

| Command | Exactly as FLEX+ sends it | Who gets it |
|---|---|---|
| `config` | `{"type":"config","id":"<id>","report_interval_seconds":<s>}` | Every device: when FLEX+ registers it, when its interval changes in the app, and again under a new id when one goes unanswered |
| `rules` | `{"type":"rules","id":"<id>","max_reduce_minutes":<n>,"min_gap_minutes":<n>,"daily_cap_minutes":<n>,"heartbeat_timeout_minutes":<n>,"switch_id":<n>}` | A device linked in the app as an actuator: when it is linked, when its rules are saved, and again under a new id when one goes unanswered |
| `heartbeat` | `{"type":"heartbeat","ts":<unix s>}` | A linked device, right before every `reduce`, and every 60 seconds while its last state says `reduced: true` or a `reduce` or `release` to it is unanswered. A storage device, right before every `setpoint`, and every 60 seconds while a setpoint it accepted is open in FLEX+ or a `setpoint` or `stop` to it is unanswered |
| `reduce` | `{"type":"reduce","id":"<id>","until":<unix s>}` | A linked device, when a person asks for a reduction |
| `release` | `{"type":"release","id":"<id>"}` | A linked device, when a person asks to end one |
| `setpoint` | `{"type":"setpoint","id":"<id>","power_w":<W>,"until":<unix s>}` | A storage device, when a person starts a setpoint |
| `stop` | `{"type":"stop","id":"<id>"}` | A storage device, when a person stops one |
| `watch` | `{"type":"watch","seconds":<s>,"id":"<id>"}` | Every device, while a person has its live readings open in FLEX+'s app, renewed before the previous one runs out |

`<id>` is a UUID FLEX+ chooses per command. A `watch` carries a string FLEX+ builds around a
UUID, such as `live-9b2e4f6a-1c3d-4e5f-8a7b-6c5d4e3f2a1b`; the device treats every `id` as an
opaque string and echoes it as it came. `until` and the heartbeat's
`ts` are whole unix seconds on FLEX+'s clock. FLEX+ never sends a `reduce` for longer than the actuator's
`max_reduce_minutes`, but the device checks for itself. Likewise FLEX+ never sends a `setpoint`
above the maximum power the battery was registered with in FLEX+, and the device still checks
its own maximum ([Storage ceilings](#storage-ceilings)).

A device handles every message on `<thing>/ems/cmd` in this order.

1. When the message is not a JSON object: answer `bad_command`, without an `id`.
2. When it has an `id` that is not a string of at most 64 characters: answer `bad_command`,
   without an `id`.
3. Otherwise, by `type`, on a meter:
   - `heartbeat`, `config`, `rules` and `watch` are handled as below, with or without valid
     rules.
   - `reduce` and `release` are answered `no_rules` while the device holds no valid rules, and
     handled as below once it does.
   - Any other `type`, or none: answer `bad_command`. So a meter answers `setpoint` and `stop`
     with `bad_command`; FLEX+ sends them to storage devices only.
4. Otherwise, by `type`, on a storage device:
   - `heartbeat`, `config` and `watch` are handled as below.
   - `setpoint` and `stop` are handled as [`setpoint`](#setpoint) and [`stop`](#stop) say.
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
  device's setpoint, is not touched.

### `rules`

The device checks the five rules one at a time, in this order: `max_reduce_minutes`,
`min_gap_minutes`, `daily_cap_minutes`, `heartbeat_timeout_minutes`, `switch_id`. For each rule
it checks first that it is a whole number, then that it is in range. The first failure ends the
check and is the answer:

- missing, or not a whole number: answer `bad_command` with `"field": "<rule name>"`;
- a whole number outside its allowed range ([Relay rules and ceilings](#relay-rules-and-ceilings)):
  answer `rules_above_ceiling` with `"field": "<rule name>"`. The name holds for a value below
  the range too.

So the order of the rules decides, not the kind of failure. A command whose
`daily_cap_minutes` is `"240"` and whose `switch_id` names no switch is answered `bad_command`
with `"field": "daily_cap_minutes"`. Either way nothing changes.

When all five pass, the device stores them so they survive a restart, applies them at once,
and answers `rules` with a `rules` field holding the five values now in force, each a JSON
integer. A rules command is accepted with or without rules held before. While reduced:

- when `switch_id` changes, the device releases the old switch at once and ends the reduction,
  as a `release` would: the next `min_gap_minutes` counts from now, and the reduced seconds so
  far count toward the daily cap. The `rules` answer, with `"reduced": false`, is the only
  message; the device sends no separate release;
- otherwise the reduction goes on under the new rules, and ends within 5 seconds when they forbid
  it ([Fallback](#fallback)), with that rule's reason.

FLEX+ compares the `rules` the device returns with the ones it sent. When they differ, FLEX+
records the command as refused and shows the rules as not applied.

### `reduce`

The device checks, in this order, and answers the first refusal that applies. Nothing changes on
a refusal.

| Order | Refused when | Answer |
|---|---|---|
| 1 | The device clock is not synced | `time_not_synced` |
| 2 | `until` is missing, not a number, or not later than the device clock | `bad_until` |
| 3 | The heartbeat is lost: none held, or the device clock minus the heartbeat time is more than `heartbeat_timeout_minutes` × 60 seconds | `no_heartbeat` |
| 4 | Already reduced, and the device clock has reached the reduction's start plus `max_reduce_minutes` × 60 seconds | `max_duration` |
| 5 | Not reduced, and less than `min_gap_minutes` × 60 seconds have passed since the last reduction ended | `min_gap` |
| 6 | The reduced seconds in the current UTC day have reached `daily_cap_minutes` × 60 | `daily_cap` |

When none applies: if the device was released, it switches to reduced and the reduction starts
now; if it was already reduced, the reduction keeps its start. Either way the reduction now ends
at `until`, which may move it later or earlier. Answer `reduce`.

### `release`

The device switches to released, if it was not already, and answers `release`. When it was
reduced, the reduction ends now, which is when the next `min_gap_minutes` starts counting.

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
| `setpoint_w` | integer or null | yes, from a storage device; never from a meter | The setpoint the device follows now, after whatever the message reports, in W as a JSON integer, signed as `power_w` (charging positive). `null` while the device is under its own control. It stays the setpoint while the device holds 0 W at a state-of-charge limit ([Storage ceilings](#storage-ceilings)) |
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
| `setpoint_above_ceiling` | Storage device | A `setpoint` was refused because `power_w` is beyond the device's own maximum ([Storage ceilings](#storage-ceilings)) | the command's | No; a running setpoint goes on |
| `max_duration`, `daily_cap` | Meter | Answering a `reduce`: refused. Sent on its own: the device released on that rule | as an answer, the command's; on its own, never | No |
| `time_not_synced` | Every device | Answering a `reduce`, a `setpoint` or a `watch`: refused. Sent on its own: a meter released because its clock lost sync while reduced, or a storage device returned to its own control because its clock lost sync while it followed a setpoint | as an answer, the command's; on its own, never | On its own, yes; as an answer, no |
| `until_passed`, `heartbeat_timeout` | Every device | A meter released on that rule, or a storage device returned to its own control on it | never | Yes |
| `switch_off` | Meter | The switch left reduced without the device asking, by a local button or the vendor's own app for example | never | No |
| `local_override` | Storage device | The device left a setpoint for its own control without FLEX+ asking, by the vendor's own app or a local control for example | never | Yes |
| `no_switch` | Storage device | It answers a `rules`, `reduce` or `release`: it has no switch | the command's | No |
| `bad_command` | Every device | The message was not a command, or a command was malformed (see [Commands](#commands)), a `watch` with a bad `seconds` included | the command's, except for steps 1 and 2 of the handling order | No |
| `device_error` | Every device | Optional; see [Error reports](#error-reports). The device caught an error and carried on | never | No |

How FLEX+ reads them:

- `config`, `rules`, `reduce`, `release`, `setpoint` and `stop` with an `id` mark that command
  carried out. The reason must match the command's `type`. A `rules` answer marks the rules
  applied only when its `rules` object holds the values FLEX+ sent. A carried-out `stop` ends
  the setpoint FLEX+ has open for the device.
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
- it answers a command with `config`, `rules`, `reduce`, `release`, `setpoint` or `stop` and
  that is not the command's `type`, as `release` for a `reduce` or `stop` for a `setpoint`;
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

When the device reconnects to the broker, it publishes its last state again, retained, as it
was. A state it could not publish while disconnected is published then, so FLEX+ learns of a
release, or a return to own control, the device made during an outage. This is a must: without
it FLEX+ keeps a reduction or a setpoint open that the device has ended. The last state is the last one other than a `device_error`: an error
report says what happened once, and is never the state a reconnect republishes.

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

## Relay rules and ceilings

This section is a meter's. A storage device gets no rules; its ceilings are fixed by this file
([Storage ceilings](#storage-ceilings)).

FLEX+ sends the rules; the device enforces them. The allowed ranges are ceilings the device
holds itself, in its firmware, and FLEX+ cannot change them. They are on the device so that an
EMS that misbehaves, or someone who takes it over, still cannot cut a circuit without limit.

| Rule | Allowed, whole numbers | Enforced as |
|---|---|---|
| `max_reduce_minutes` | 1 to 120 | The longest reduction, extensions by later reduces included |
| `min_gap_minutes` | 5 or more | The shortest time from the end of one reduction to the start of the next |
| `daily_cap_minutes` | 1 to 480 | The most reduced minutes per UTC day |
| `heartbeat_timeout_minutes` | 2 to 15 | Release, and refuse reductions, once the last heartbeat is older than this |
| `switch_id` | 0 or more, naming a switch the device has | Which of the device's switches the rules govern. A device with one switch calls it 0 |

A device may narrow a range to what its hardware can honour, and refuse a value outside the
narrower range with `rules_above_ceiling`. It never widens one.

The device stores the rules it accepted so they survive a restart. At start, stored rules that
fail the checks above count as none.

## Fallback

These rules are a meter's. A storage device returns to its own control by
[Storage fallback](#storage-fallback).

The device returns the load to normal on its own, without FLEX+, by these rules. "Release on a
rule" means: switch to released, end the reduction (its end is when the next `min_gap_minutes`
starts), and publish a state with the reason named and no `id`.

1. **`until`.** While reduced, when the device clock reaches `until`, release with
   `until_passed`.
2. **Longest reduction.** While reduced, when the device clock reaches the reduction's start plus
   `max_reduce_minutes` × 60 seconds, release with `max_duration`. A reduce that extends a
   reduction moves `until` and never the start.
3. **Daily cap.** The device counts the seconds it is reduced in each UTC day, from 00:00 UTC.
   While reduced, when that count reaches `daily_cap_minutes` × 60, release with `daily_cap`.
4. **Heartbeat.** While reduced, when the device clock minus the heartbeat time is more than
   `heartbeat_timeout_minutes` × 60 seconds, release with `heartbeat_timeout`. With a 3-minute
   timeout and a heartbeat time of 1000, the rule does not hold at 1180 and holds from 1181, so
   by rule 8 the device releases between 1181 and 1186. The heartbeat time is set as under
   [`heartbeat`](#heartbeat).
5. **Minimum gap.** While released, a reduce less than `min_gap_minutes` × 60 seconds after the
   last reduction ended is refused with `min_gap`. This rule refuses; it never releases.
6. **Start.** Every start of the device, a power cut and a firmware restart included, leaves the
   switch released. Then the device publishes `boot` if it holds valid rules, `no_rules` if
   not, and `no_config` as well if it holds no valid interval. All have `"reduced": false`.
7. **Switched off locally.** While reduced, when the switch goes to released by anything other
   than this profile, the device ends the reduction and publishes `switch_off`.
8. **How often.** While reduced, the device checks rules 1 to 4 at least every 5 seconds, and
   releases within 5 seconds after a rule first holds, never before. When several hold at the
   same check, the reason is the first of `heartbeat_timeout`, `max_duration`, `daily_cap`,
   `until_passed`.
9. **New rules.** Rules 1 to 4 apply to rules stored by a `rules` command from the next check
   on, also during a reduction that started under the old ones.
10. **Clock lost.** While reduced, when the device clock stops being synced, release with
    `time_not_synced`, at the latest at the next check of rule 8. Rules 1 to 4 are measured on
    the clock, so this rule comes before them. The reduction ends at the last synced check,
    for `min_gap_minutes` and the daily cap alike. See
    [When the clock is not synced](#when-the-clock-is-not-synced).
11. **Across a restart.** The device must keep the daily count and the end of the last
    reduction across a restart, stored as [Start and stored settings](#start-and-stored-settings)
    says. A reduction the device was in when it stopped counts as ended at its last write.
    Without this, a power cut or a crash would reset the daily cap, so a device that restarts
    could keep its load off for longer than the cap allows.

The device should also give its switch an independent timer when it reduces, set to the earlier
of `until` and the end of the longest reduction, that releases the switch even if the device's
firmware stops. It counts elapsed seconds and needs no time source. Without one, a firmware that
hangs while reduced keeps the load off until the device restarts.

This profile does not define a switch moved into reduced by anything but a `reduce`. A device
should not allow it.

## When the clock is not synced

This section is a meter's. [A storage device without a synced clock](#a-storage-device-without-a-synced-clock)
is a storage device's.

A device can lose its time source at any moment, also during a reduction. Every time limit the
device enforces (`until`, the longest reduction, the daily cap, the heartbeat timeout) is
measured on its clock, so a device without one cannot enforce any of them. It therefore ends a
reduction the moment it notices, rather than hold a load off with no limit it can keep.

When the clock stops being synced while the switch is reduced, the device releases at once
(fallback rule 10): it switches to released, ends the reduction, and publishes, without an
`id`:

```json
{"v": 1, "reduced": false, "reason": "time_not_synced", "ts": null}
```

For `min_gap_minutes` and the daily cap, the reduction ends at the last device-clock time at
which the device was still synced: its last synced check. So the daily count misses at most
the 5 seconds between two checks.

FLEX+ ends the reduction it has open for the device on that message, as on any release the
device makes on its own. A device that was released when its clock went publishes nothing for
it.

Until its clock is synced again:

| What | The device |
|---|---|
| Telemetry | Sends none. Report times pass untaken; once synced it reports from the next multiple, with averages over the whole gap ([When the device reports](#when-the-device-reports), rule 6) |
| State messages | Sends them as usual, with `"ts": null` |
| `heartbeat` | Changes nothing and gets no answer. One with a `ts` that is not a number is still `bad_command` |
| `reduce` | Refuses every one with `time_not_synced`, echoing its `id` |
| Live messages | Sends none. A running watch ends when the clock stops being synced |
| `watch` | Refuses every one with `time_not_synced`, echoing its `id`. One with a bad `seconds` is still `bad_command` |
| `release`, `config`, `rules` | Carries them out and answers as usual |

Once synced, the device reduces again only on a new `reduce`, checked as any other, and
publishes live messages again only on a new `watch`.

A hardware timer could end a reduction without a clock, but the timer is only a "should" in this
profile ([Fallback](#fallback)). A device without one that kept its reduction through a lost
clock would have nothing left to end it, so every device releases.

## Start and stored settings

This section is a meter's. [A storage device at start](#a-storage-device-at-start) is a storage
device's.

A device stores these so they survive a restart. Nothing else needs storing.

| What it stores | When it writes it |
|---|---|
| The reporting interval | When it accepts a `config` |
| The rules | When it accepts a `rules` |
| The daily count: the UTC day, and the seconds the switch was reduced in that day, a running reduction's seconds up to the write included | When a reduction ends, and at least every 60 seconds while reduced |
| The end of the last reduction, as device-clock seconds | With the daily count |

A reduction ends on a `release`, on any release by a fallback rule, on a `rules` that moves
`switch_id`, and on a local switch-off. The stored end is the time the reduction ended: the
release time, or after a lost clock the last synced check (fallback rule 10). While the switch
is reduced, each write stores its own device-clock time as the end, so a reduction the device
never got to end has one.

At start the device:

1. leaves the switch released (fallback rule 6);
2. reads its stored rules; publishes `boot` when they are valid, `no_rules` when there are none
   or they fail the checks;
3. reads its stored interval; when it is valid, reports on its multiples once the clock is
   synced; when there is none or it is not one of the ten allowed values, publishes `no_config`
   and reports nothing until a `config` arrives;
4. reads its stored daily count and end of the last reduction. A reduction that was in progress
   when the device stopped counts as ended at the last write, for `min_gap_minutes` and the
   daily cap. A count stored for an earlier UTC day counts as zero. The device publishes
   nothing about them; its start messages are only those steps 2 and 3 name.

A device fresh from the vendor holds none of these, so its first messages are `no_rules` and
`no_config`, its daily count is zero, and no earlier reduction holds back its first reduce. When FLEX+ registers it, FLEX+ sends a `config`. A device that is never linked as
an actuator never gets rules and answers every `reduce` and `release` with `no_rules`, which is
right for a meter nobody steers.

## A device without a switch

This section is about a meter without a switch. A storage device has no switch either, and
answers these commands as [`rules`, `reduce` and `release` on a storage device](#rules-reduce-and-release-on-a-storage-device)
says.

FLEX+ sends `rules`, `heartbeat`, `reduce` and `release` only to a meter someone has linked in
FLEX+'s app as an actuator. A meter without a switch is not linked, so normally it only ever
receives `config` and `watch`. It still handles every command, because a person can link it by
mistake:

- `config`, `heartbeat` and `watch` as any device.
- `rules`: refused with `rules_above_ceiling` and `"field": "switch_id"`, because no
  `switch_id` names a switch it has. The four rules before it are checked first, as for any
  device, so a malformed one among them is answered `bad_command` with its own name. Either
  way FLEX+ shows the rules as not applied.
- `reduce` and `release`: answered `no_rules`, since it never holds rules.

Its state is always `"reduced": false`, and its only unprompted state messages are `no_rules`
at start, `no_config` at start when it holds no interval, and `device_error` if it sends error
reports.

## Storage devices

A storage device is a battery, or another store of electrical energy, that meters its own power
where it connects to the site. FLEX+ registers it as a battery, never as a meter: a person adds
it in FLEX+'s app as a sensor of a battery, together with the most power FLEX+ may ask of it,
which registers it, issues its identity and sends it a `config` as for a meter. FLEX+ stores its
readings as the battery's and does not add them to the hub's quarter-hour totals, which come
from meters.

A storage device has no switch and is never linked as an actuator. FLEX+ sends it `config`,
`watch`, `heartbeat`, `setpoint` and `stop`, and never `rules`, `reduce` or `release`. Under
FLEX+'s control it follows a setpoint; otherwise it is under its own control.

These hold for a storage device as for a meter: [Identity and connection](#identity-and-connection),
except how it is registered, which the first paragraph of this chapter says,
[Receiving and keeping the bundle](#receiving-and-keeping-the-bundle), [Topics](#topics),
[Messages in general](#messages-in-general), [Telemetry](#telemetry), [Live view](#live-view),
the commands [`heartbeat`](#heartbeat), [`config`](#config) and [`watch`](#watch),
[State messages](#state-messages) and [Error reports](#error-reports). For a storage device
this chapter takes the place of [Relay rules and ceilings](#relay-rules-and-ceilings),
[`rules`](#rules), [`reduce`](#reduce), [`release`](#release), [Fallback](#fallback),
[When the clock is not synced](#when-the-clock-is-not-synced),
[Start and stored settings](#start-and-stored-settings) and
[A device without a switch](#a-device-without-a-switch).

### Storage telemetry

A storage device's report holds every key of [Telemetry](#telemetry), under the same rules, and
the three keys below. It measures its power and counters where it connects to the site, on the
grid's side of its inverter:

- `energy_import_wh` counts the energy charged and `energy_export_wh` the energy discharged.
  Both are counters as [The counters](#the-counters) defines them: they only grow, and are never
  reset or sent as `null`.
- `power_w` is the average from the counters as [The averages](#the-averages) defines it, so
  charging is positive and discharging negative.
- The phase keys are allowed as for a meter.

| Key | Type | Unit | Required | Meaning |
|---|---|---|---|---|
| `soc_pct` | number | % | yes, never null | State of charge at `ts`: the share of `capacity_wh` stored, from 0 to 100 |
| `capacity_wh` | number | Wh | yes, never null | Usable capacity at `ts`: the energy the device holds from empty to full as it counts them for `soc_pct`. Greater than 0 |
| `stored_energy_wh` | number | Wh | yes, never null | Energy stored at `ts`, from 0 to `capacity_wh`. A level, not a counter: it goes down as the device discharges |

The three are read at `ts`, as the counters are; they are not averages. A device that cannot
read them sends no report for that interval, as for its counters.

FLEX+ also rejects a storage device's report, storing none of it, when:

- `soc_pct`, `capacity_wh` or `stored_energy_wh` is missing or `null`;
- `soc_pct` is below 0 or above 100. 0 and 100 are accepted;
- `capacity_wh` is 0 or less;
- `stored_energy_wh` is below 0.

FLEX+ does not check that `stored_energy_wh` is at most `capacity_wh`, or that it agrees with
`soc_pct`. A storage device sends no `online` key: FLEX+ derives that from its messages, as for
a meter, and rejects a report that carries one.

A storage device's live messages are a meter's ([Live messages](#live-messages)): `power_w` now,
charging positive, and the phase keys it can read. A live message carries no storage key.

### `setpoint`

```json
{"type":"setpoint","id":"<id>","power_w":<W>,"until":<unix s>}
```

`power_w` is the power to hold in W, signed as in telemetry: positive charges, negative
discharges, and 0 holds the battery idle while it stays under FLEX+'s control. `until` is when
the setpoint ends. A setpoint is carried out at once; it has no start time.

The device checks, in this order, and answers the first refusal that applies. Nothing changes on
a refusal: a setpoint the device follows goes on to its own `until`.

| Order | Refused when | Answer |
|---|---|---|
| 1 | The device clock is not synced | `time_not_synced` |
| 2 | `power_w` is missing or not a whole number | `bad_command` |
| 3 | `until` is missing, not a number, not later than the device clock, or more than 86400 seconds (24 hours) later than the device clock | `bad_until` |
| 4 | The heartbeat is lost: none held, or the device clock minus the heartbeat time is more than 300 seconds | `no_heartbeat` |
| 5 | `power_w` is above the device's maximum charge power, or below minus its maximum discharge power | `setpoint_above_ceiling` |

When none applies, the device leaves its own control, or the setpoint it followed, and from now
until `until` charges or discharges at `power_w`, measured as telemetry measures power, as
closely as its inverter allows. A later setpoint replaces the earlier one and its `until`, which
may move the end later or earlier. Answer `setpoint`, with `setpoint_w` equal to `power_w`.

So a `power_w` exactly at the maximum charge power is followed and one W more is refused, and
an `until` one second after the device clock is accepted while one equal to it is refused.

### `stop`

```json
{"type":"stop","id":"<id>"}
```

The device returns to its own control if it followed a setpoint, and answers `stop` with
`"setpoint_w": null`. Under its own control already, it answers `stop` all the same, so FLEX+
can always end what it believes is running. A `stop` is carried out with the clock synced or
not, and with or without a heartbeat held.

### Storage ceilings

These ceilings are fixed by this file and held by the device in its firmware. FLEX+ cannot
change them, and there is no rules command for a storage device. They are on the device so that
an EMS that misbehaves, or someone who takes it over, still cannot drive a battery without
limit.

| Ceiling | Value | Enforced as |
|---|---|---|
| Heartbeat timeout | 5 minutes | Refuse a setpoint, and return to own control, once the device clock minus the heartbeat time is more than 300 seconds |
| Furthest `until` | 24 hours | Refuse a setpoint whose `until` is more than 86400 seconds after the device clock |
| Maximum charge power | The device's own, in W | Refuse a setpoint whose `power_w` is above it |
| Maximum discharge power | The device's own, in W, as a positive number | Refuse a setpoint whose `power_w` is below minus it |

The two maximums are the most the device can charge or discharge, as it holds them in its own
settings. FLEX+ does not know them; the maximum a person registers in FLEX+ only bounds what
FLEX+ sends.

At its state-of-charge limits the device holds 0 W and keeps the setpoint. While it follows a
setpoint with a positive `power_w` and is full, or one with a negative `power_w` and is empty,
by its own limits of full and empty, it neither charges nor discharges. `setpoint_w` stays the
setpoint, this is not a return to its own control, and the device sends no state message for
it. It follows `power_w` again as soon as it can. The same holds when the device's own
protection, such as a temperature or cell-voltage limit, lets it carry less than `power_w`: it
carries what it may, keeps the setpoint and sends no state message.

### Storage fallback

The device returns to its own control on its own, without FLEX+, by these rules. "Return on a
rule" means: stop following the setpoint, run under its own control, and publish a state with
`"setpoint_w": null`, the reason named and no `id`.

1. **`until`.** While following a setpoint, when the device clock reaches `until`, return with
   `until_passed`.
2. **Heartbeat.** While following a setpoint, when the device clock minus the heartbeat time is
   more than 300 seconds, return with `heartbeat_timeout`. With a heartbeat time of 1000, the
   rule does not hold at 1300 and holds from 1301, so by rule 6 the device returns between 1301
   and 1306. The heartbeat time is set as under [`heartbeat`](#heartbeat).
3. **Clock lost.** While following a setpoint, when the device clock stops being synced, return
   with `time_not_synced` and `"ts": null`, at the latest at the next check of rule 6. Rules 1
   and 2 are measured on the clock, so this rule comes before them. See
   [A storage device without a synced clock](#a-storage-device-without-a-synced-clock).
4. **Start.** Every start of the device, a power cut and a firmware restart included, leaves it
   under its own control. A setpoint is not stored across a restart. The device publishes
   `boot`, and `no_config` as well if it holds no valid interval, both with
   `"setpoint_w": null`.
5. **Left locally.** While following a setpoint, when the device leaves it by anything other
   than this profile, by the vendor's own app or a local control for example, it goes on under
   its own control and publishes `local_override`.
6. **How often.** While following a setpoint, the device checks rules 1 and 2 at least every 5
   seconds, and returns within 5 seconds after a rule first holds, never before. When both hold
   at the same check, the reason is `heartbeat_timeout`.

Holding 0 W at a state-of-charge limit is none of these ([Storage ceilings](#storage-ceilings)).

A device that drives a separate inverter or battery controller should give each power command
it sends there the controller's own timeout, ending at `until` at the latest, so that the
battery returns to its own control even if the device's firmware stops. Without one, a firmware
that hangs while following a setpoint keeps the battery charging or discharging until the device
restarts.

### A storage device without a synced clock

A storage device can lose its time source at any moment, also while it follows a setpoint.
`until` and the heartbeat timeout are measured on its clock, so it returns to its own control
the moment it notices (fallback rule 3), and publishes, without an `id`:

```json
{"v": 1, "setpoint_w": null, "reason": "time_not_synced", "ts": null}
```

FLEX+ ends the setpoint it has open for the device on that message. A device under its own
control when its clock went publishes nothing for it.

Until its clock is synced again:

| What | The device |
|---|---|
| Telemetry | Sends none, as a meter ([When the clock is not synced](#when-the-clock-is-not-synced)) |
| State messages | Sends them as usual, with `"ts": null` |
| `heartbeat` | Changes nothing and gets no answer. One with a `ts` that is not a number is still `bad_command` |
| `setpoint` | Refuses every one with `time_not_synced`, echoing its `id`, before any other check |
| Live messages and `watch` | As a meter: no live messages, every `watch` refused with `time_not_synced` |
| `stop`, `config` | Carries them out and answers as usual |
| `rules`, `reduce`, `release` | Answers `no_switch` |

Once synced, the device follows a setpoint again only on a new `setpoint`, checked as any other.

### A storage device at start

A storage device stores one thing so that it survives a restart: the reporting interval, written
when it accepts a `config`. It stores no rules, no daily count and no setpoint.

At start the device:

1. is under its own control (fallback rule 4) and publishes `boot`;
2. reads its stored interval; when it is valid, reports on its multiples once the clock is
   synced; when there is none or it is not one of the ten allowed values, publishes `no_config`
   and reports nothing until a `config` arrives;
3. holds no heartbeat time, so it refuses every `setpoint` with `no_heartbeat` until a heartbeat
   arrives.

A storage device fresh from the vendor therefore publishes `boot` and `no_config`. When FLEX+
registers it, FLEX+ sends a `config`.

### `rules`, `reduce` and `release` on a storage device

FLEX+ never sends these to a storage device. When one arrives all the same, the device answers
`no_switch`, echoing the command's `id`, checks none of its fields and changes nothing. It does
so with the clock synced or not. A storage device never sends `no_rules`, `rules`,
`rules_above_ceiling`, `reduce`, `release`, `min_gap`, `max_duration`, `daily_cap` or
`switch_off`, and never a `reduced` key.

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
| Telemetry | `PowerMeasurement`: `measurement_timestamp`, and `values` as `PowerValue`s with `commodity_quantity` `ELECTRIC.POWER.L1` to `L3` for the phases | S2 measures power at an instant. The profile's power is the average over the interval, and the profile carries energy counters, which no S2 message has. Reports come on a fixed clock, not on change |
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
| The thing name and certificate | `ResourceManagerDetails` (`resource_id`, `manufacturer`, `model`) | The profile has no details message; identity is the certificate FLEX+ issued |

## Worked example

A meter with one switch, thing name `acme-em-0042`, reporting every 300 seconds. All times are
on 2026-12-07, UTC. Messages from the device are on `acme-em-0042/ems/telemetry` or
`acme-em-0042/ems/state`; commands from FLEX+ are on `acme-em-0042/ems/cmd`.

**08:57:42, the device starts fresh.** It holds no rules and no interval.

```json
{"v":1,"reduced":false,"reason":"no_rules","ts":1796633862}
{"v":1,"reduced":false,"reason":"no_config","ts":1796633862}
```

**08:58:30, FLEX+ registers it** and sends the interval. The device stores it and answers.

```json
{"type":"config","id":"6f1c2a4e-8b3d-4c5f-9e7a-0d1b2c3d4e5f","report_interval_seconds":300}
{"v":1,"reduced":false,"reason":"config","ts":1796633910,"id":"6f1c2a4e-8b3d-4c5f-9e7a-0d1b2c3d4e5f"}
```

**09:00:00, the first report.** No previous report, so `power_w` is null.

```json
{"v":1,"ts":1796634000,"energy_import_wh":1523400.0,"energy_export_wh":20010.5,"power_w":null}
```

**09:05:00.** 200 Wh imported in 300 seconds: 200 × 3600 / 300 = 2400 W.

```json
{"v":1,"ts":1796634300,"energy_import_wh":1523600.0,"energy_export_wh":20010.5,"power_w":2400.0}
```

**09:05:20, the owner links the device as an actuator** with these rules. The device checks them,
stores them, and answers with the values in force.

```json
{"type":"rules","id":"0b6f3c2e-5d1a-4e8f-9a7b-1c2d3e4f5a60","max_reduce_minutes":30,"min_gap_minutes":15,"daily_cap_minutes":240,"heartbeat_timeout_minutes":3,"switch_id":0}
{"v":1,"reduced":false,"reason":"rules","ts":1796634320,"id":"0b6f3c2e-5d1a-4e8f-9a7b-1c2d3e4f5a60","rules":{"max_reduce_minutes":30,"min_gap_minutes":15,"daily_cap_minutes":240,"heartbeat_timeout_minutes":3,"switch_id":0}}
```

**09:06:00, a person asks for 15 minutes.** FLEX+ sends a heartbeat and then the reduce, ending at
09:21:00. The heartbeat gets no answer. The reduce passes every check, and the switch goes to
reduced.

```json
{"type":"heartbeat","ts":1796634360}
{"type":"reduce","id":"a3e9d7c1-2b4f-4a6e-8c0d-9f1e2d3c4b5a","until":1796635260}
{"v":1,"reduced":true,"reason":"reduce","ts":1796634361,"id":"a3e9d7c1-2b4f-4a6e-8c0d-9f1e2d3c4b5a"}
```

**09:07:00 and 09:08:00, heartbeats** while the device is reduced. No answers.

```json
{"type":"heartbeat","ts":1796634420}
{"type":"heartbeat","ts":1796634480}
```

**09:10:00.** The load is off: 50 Wh in 300 seconds is 600 W.

```json
{"v":1,"ts":1796634600,"energy_import_wh":1523650.0,"energy_export_wh":20010.5,"power_w":600.0}
```

**The heartbeats stop** after 09:08:00, because FLEX+ lost its link. The heartbeat time is
1796634480 and the timeout 180 seconds, so the heartbeat is lost from 1796634661 (09:11:01) on.
The device's 5-second check releases at 09:11:03, well before `until`.

```json
{"v":1,"reduced":false,"reason":"heartbeat_timeout","ts":1796634663}
```

**09:15:00.** The load runs again.

```json
{"v":1,"ts":1796634900,"energy_import_wh":1523800.0,"energy_export_wh":20010.5,"power_w":1800.0}
```

**09:16:00, FLEX+ is back** and a person asks for another 15 minutes. Only 297 seconds have
passed since the reduction ended, less than the 900 of `min_gap_minutes`, so the device refuses
and the switch stays released.

```json
{"type":"heartbeat","ts":1796634960}
{"type":"reduce","id":"c7d5b3a1-9e8f-4d2c-b1a0-5e6f7a8b9c0d","until":1796635860}
{"v":1,"reduced":false,"reason":"min_gap","ts":1796634961,"id":"c7d5b3a1-9e8f-4d2c-b1a0-5e6f7a8b9c0d"}
```

**09:16:30, the owner opens the device's live readings.** FLEX+ sends a watch for 60 seconds.
The device sends no state message; it starts a watch that ends at 09:17:30 and publishes on
`acme-em-0042/ems/live`, the first 2 seconds later.

```json
{"type":"watch","seconds":60,"id":"live-9b2e4f6a-1c3d-4e5f-8a7b-6c5d4e3f2a1b"}
{"v":1,"ts":1796634992,"power_w":1795.4,"power_w_l1":610.2,"power_w_l2":702.5,"power_w_l3":482.7,"voltage_v_l1":231.4,"voltage_v_l2":229.8,"voltage_v_l3":230.6,"current_a_l1":2.71,"current_a_l2":3.12,"current_a_l3":2.15,"power_factor_l1":0.97,"power_factor_l2":0.98,"power_factor_l3":0.97}
{"v":1,"ts":1796634994,"power_w":1801.0,"power_w_l1":612.0,"power_w_l2":704.1,"power_w_l3":484.9,"voltage_v_l1":231.5,"voltage_v_l2":229.9,"voltage_v_l3":230.6,"current_a_l1":2.72,"current_a_l2":3.13,"current_a_l3":2.16,"power_factor_l1":0.97,"power_factor_l2":0.98,"power_factor_l3":0.97}
```

**09:16:50, the readings are still open**, so FLEX+ renews the watch. The end moves to 09:17:50;
the live messages stay on their schedule, at 09:16:52, 09:16:54 and on. When the owner closes
the view, the renewals stop and the watch runs out at the last end it was given.

```json
{"type":"watch","seconds":60,"id":"live-2d4c6e8a-0b1f-4a3c-9e5d-7f6a8b9c0d1e"}
```

A three-phase meter adds the phase keys. Here phase 1 exports 100 Wh while phases 2 and 3 import
90 Wh and 40 Wh, over 300 seconds after a report at `ts` 1796634000:

```json
{"v":1,"ts":1796634300,
 "energy_import_wh":1500130.0,"energy_export_wh":20110.5,"power_w":360.0,
 "energy_import_wh_l1":400000.0,"energy_export_wh_l1":15100.0,"power_w_l1":-1200.0,
 "energy_import_wh_l2":500090.0,"energy_export_wh_l2":2500.0,"power_w_l2":1080.0,
 "energy_import_wh_l3":600040.0,"energy_export_wh_l3":2510.5,"power_w_l3":480.0}
```

### A storage device

A battery, thing name `acme-bat-0007`, reporting every 300 seconds, with 10000 Wh usable and
its own maximums of 5000 W charging and 5000 W discharging. It was registered in FLEX+ with a
maximum of 6 kW. All times are on 2026-12-07, UTC; topics are as in the meter's example, under
`acme-bat-0007/`.

**09:58:10, the device starts fresh,** under its own control, with no interval.

```json
{"v":1,"setpoint_w":null,"reason":"boot","ts":1796637490}
{"v":1,"setpoint_w":null,"reason":"no_config","ts":1796637490}
```

**09:59:00, FLEX+ registers it** and sends the interval.

```json
{"type":"config","id":"2c7e9a4b-6d1f-4b3a-8e5c-1f2a3b4c5d6e","report_interval_seconds":300}
{"v":1,"setpoint_w":null,"reason":"config","ts":1796637540,"id":"2c7e9a4b-6d1f-4b3a-8e5c-1f2a3b4c5d6e"}
```

**10:00:00, the first report.** Its own control keeps it idle; `power_w` is null as in any first
report.

```json
{"v":1,"ts":1796637600,"energy_import_wh":812300.0,"energy_export_wh":745100.0,"power_w":null,"soc_pct":62.0,"capacity_wh":10000,"stored_energy_wh":6200}
```

**10:02:00, a person starts a setpoint** to charge at 3600 W for 30 minutes. FLEX+ sends a
heartbeat and then the setpoint, ending at 10:32:00. The setpoint passes every check.

```json
{"type":"heartbeat","ts":1796637720}
{"type":"setpoint","id":"8d4f2b6a-3c1e-4f7a-9b5d-2e3f4a5b6c7d","power_w":3600,"until":1796639520}
{"v":1,"setpoint_w":3600,"reason":"setpoint","ts":1796637720,"id":"8d4f2b6a-3c1e-4f7a-9b5d-2e3f4a5b6c7d"}
```

**10:03:00 to 10:09:00, a heartbeat every minute,** the first and the last shown here. No
answers.

```json
{"type":"heartbeat","ts":1796637780}
{"type":"heartbeat","ts":1796638140}
```

**10:05:00 and 10:10:00.** 180 Wh charged in the 180 seconds since 10:02:00, an average of
180 × 3600 / 300 = 2160 W over the interval; then 300 Wh in a full interval, 3600 W.

```json
{"v":1,"ts":1796637900,"energy_import_wh":812480.0,"energy_export_wh":745100.0,"power_w":2160.0,"soc_pct":63.8,"capacity_wh":10000,"stored_energy_wh":6380}
{"v":1,"ts":1796638200,"energy_import_wh":812780.0,"energy_export_wh":745100.0,"power_w":3600.0,"soc_pct":66.8,"capacity_wh":10000,"stored_energy_wh":6680}
```

**The heartbeats stop** after 10:09:00, because FLEX+ lost its link. The heartbeat time is
1796638140 and the timeout 300 seconds, so the heartbeat is lost from 1796638441 (10:14:01) on.
The device's 5-second check returns it to its own control at 10:14:04, well before `until`.

```json
{"v":1,"setpoint_w":null,"reason":"heartbeat_timeout","ts":1796638444}
```

**10:15:00.** 244 seconds at 3600 W is 244 Wh, then idle again.

```json
{"v":1,"ts":1796638500,"energy_import_wh":813024.0,"energy_export_wh":745100.0,"power_w":2928.0,"soc_pct":69.24,"capacity_wh":10000,"stored_energy_wh":6924}
```

**10:20:00, FLEX+ is back** and a person asks to discharge at 6000 W until 10:50:00. FLEX+
allows it, within the 6 kW it was registered with, but the device's own maximum discharge is
5000 W, so the device refuses and stays under its own control.

```json
{"type":"heartbeat","ts":1796638800}
{"type":"setpoint","id":"e1a3c5b7-9d2f-4e6a-8c0b-3d4e5f6a7b8c","power_w":-6000,"until":1796640600}
{"v":1,"setpoint_w":null,"reason":"setpoint_above_ceiling","ts":1796638800,"id":"e1a3c5b7-9d2f-4e6a-8c0b-3d4e5f6a7b8c"}
```

**10:20:30, the person asks for 4000 W** until 10:50:30, which the device follows.

```json
{"type":"heartbeat","ts":1796638830}
{"type":"setpoint","id":"5b7d9f1a-2c4e-4a6b-8d0f-4e5f6a7b8c9d","power_w":-4000,"until":1796640630}
{"v":1,"setpoint_w":-4000,"reason":"setpoint","ts":1796638830,"id":"5b7d9f1a-2c4e-4a6b-8d0f-4e5f6a7b8c9d"}
```

**10:25:00.** 270 seconds at 4000 W discharged is 300 Wh, so `power_w` is negative.

```json
{"v":1,"ts":1796639100,"energy_import_wh":813024.0,"energy_export_wh":745400.0,"power_w":-3600.0,"soc_pct":66.24,"capacity_wh":10000,"stored_energy_wh":6624}
```

**10:26:00, the person stops the setpoint.** The device returns to its own control and FLEX+
stops sending heartbeats.

```json
{"type":"stop","id":"9f1b3d5c-7e2a-4c6b-a8d0-5f6a7b8c9d0e"}
{"v":1,"setpoint_w":null,"reason":"stop","ts":1796639160,"id":"9f1b3d5c-7e2a-4c6b-a8d0-5f6a7b8c9d0e"}
```

## Conformance checklist

Every device checks Connection, Every message, Telemetry, Live view and Error reports. A meter
also checks Commands, Fallback and, without a switch, A device without a switch. A storage
device checks Storage device instead of those three.

Connection

- [ ] Connects with MQTT 3.1.1 over mutual TLS to `endpoint` from `thing.json` on port 8883, verifying the server against `AmazonRootCA1.pem`.
- [ ] Client id is the thing name; no username, password or Last Will.
- [ ] Publishes only on `<thing>/ems/telemetry`, `<thing>/ems/state` and `<thing>/ems/live`; retains only on `<thing>/ems/state`.
- [ ] Subscribes to `<thing>/ems/cmd` at QoS 1, and again after every reconnect.
- [ ] Republishes its last state other than a `device_error`, retained, after every reconnect.

Every message

- [ ] Is one JSON object with `"v": 1` as a JSON integer.
- [ ] Carries no key this file does not name for it.
- [ ] Writes the values [JSON integers](#json-integers) lists as JSON integers, also when its JSON library holds numbers as floats.

Telemetry

- [ ] Sends `ts`, `energy_import_wh`, `energy_export_wh` and `power_w` in every report; counters never null.
- [ ] Counters are cumulative Wh and never reset by the device.
- [ ] `power_w` is (Δ import - Δ export) * 3600 / Δ ts, import positive, rounded no coarser than 0.1 W.
- [ ] Averages are null in the first report after start, after an interval change, when `ts` did not move forward, and when one of their counters went down.
- [ ] Sends a phase average only with that phase's two counters.
- [ ] Reports only while synced, with `ts` a multiple of the interval.
- [ ] After several report times passed untaken, reports only the latest of them.
- [ ] Reports nothing without a valid interval, and publishes `no_config` at start in that case.

Live view

- [ ] Serves a live view: answers a valid `watch` with live messages and no state message.
- [ ] Refuses a `watch` with `bad_command` when `seconds` is not a whole number from 1 to 300, then with `time_not_synced` while unsynced, echoing its `id`.
- [ ] Ends a watch `seconds` after the `watch`; a `watch` during one moves the end to the later of the two and keeps the 2-second schedule.
- [ ] Publishes on `<thing>/ems/live` at QoS 0, not retained, every 2 seconds during a watch, the first within 2 seconds of the `watch`; drops a message it cannot publish.
- [ ] Sends `v`, `ts` and `power_w` in every live message, optional keys only from the [Live messages](#live-messages) table and only with a value, power signed consumption positive.
- [ ] Ends a running watch when its clock loses sync, and starts again only on a new `watch`.

Commands

- [ ] Handles messages in the order of [Commands](#commands): not an object or bad `id` gives `bad_command` without an id; unknown `type` gives `bad_command`; `heartbeat`, `config`, `rules` and `watch` are handled with or without rules.
- [ ] Echoes a command's `id` in its answer, and sends no `id` otherwise.
- [ ] Ignores unknown fields in a command.
- [ ] `config`: allowed intervals only, otherwise `bad_config`; stored across restarts; switch untouched.
- [ ] `rules`: checks the five in order, each for a whole number and then its range, answering the first failure; `bad_command` or `rules_above_ceiling` with `field`; stored across restarts; answer carries `rules` as JSON integers.
- [ ] `rules` moving `switch_id` while reduced: releases the old switch and ends the reduction, which counts for `min_gap_minutes` and the daily cap; the `rules` answer is the only message.
- [ ] `heartbeat`: no answer when valid, with or without an `id`; counts from `min(ts, device clock)`; ignored while unsynced; `bad_command` when `ts` is not a number.
- [ ] `reduce`: `no_rules` without rules, then the six refusals in order, otherwise `reduce`; an extension keeps the start.
- [ ] `release`: `no_rules` without rules, otherwise released and `release`.
- [ ] Answers within a few seconds, well inside FLEX+'s 60.

Error reports

- [ ] May: sends `device_error` only on its own, never with an `id`, with `reduced`, or a storage device's `setpoint_w`, as held, `where` and `error` each absent or a string of at most 80 characters, and at most one in any 60 seconds.

Fallback

- [ ] Releases with `until_passed`, `max_duration`, `daily_cap` and `heartbeat_timeout` within 5 seconds after the rule holds, never before; when several hold, picks the reason as [Fallback](#fallback) rule 8 orders them.
- [ ] Refuses a reduce within `min_gap_minutes` of the last reduction's end with `min_gap`.
- [ ] Starts released, and publishes `boot` or `no_rules` (with `no_config` when it holds no interval) and nothing else, also when it stopped while reduced.
- [ ] Stores the UTC day, its reduced seconds and the end of the last reduction when a reduction ends and at least every 60 seconds while reduced.
- [ ] After a restart, counts a reduction it stopped in as ended at its last write, for `min_gap_minutes` and the daily cap, and an earlier UTC day's count as zero.
- [ ] Publishes `switch_off` when the switch is released locally.
- [ ] Refuses rules outside the ceilings, and never accepts a wider range.
- [ ] Losing clock sync while reduced: releases at once and publishes `time_not_synced` with `"ts": null` and no `id`.
- [ ] Unsynced: no telemetry, state with `"ts": null`, heartbeats change nothing, every reduce refused with `time_not_synced` echoing its `id`.
- [ ] Should: an independent hardware timer that releases the switch if the firmware stops.

A device without a switch

- [ ] Answers `rules` with `rules_above_ceiling`, `field` `switch_id`, and `reduce` and `release` with `no_rules`; `reduced` is always false; serves `watch` as any device.

Storage device

- [ ] Sends the three storage keys in every report, never null: `soc_pct` from 0 to 100, `capacity_wh` above 0, `stored_energy_wh` from 0 to `capacity_wh`; never sends `online`.
- [ ] Counts energy charged in `energy_import_wh` and discharged in `energy_export_wh`, so `power_w` is positive while charging.
- [ ] Sends no storage key in a live message.
- [ ] Sends `setpoint_w` in every state message, a JSON integer or `null`, and never `reduced`, `rules` or `field`.
- [ ] Handles messages in the order of [Commands](#commands): `heartbeat`, `config` and `watch` as any device; `setpoint` and `stop` as this file says; `rules`, `reduce` and `release` answered `no_switch`; any other `type` `bad_command`.
- [ ] Echoes a command's `id` in its answer and sends no `id` otherwise; ignores unknown fields in a command; answers within a few seconds, well inside FLEX+'s 60.
- [ ] `config`: allowed intervals only, otherwise `bad_config`; stored across restarts; setpoint untouched.
- [ ] `heartbeat`: no answer when valid; counts from `min(ts, device clock)`; ignored while unsynced; `bad_command` when `ts` is not a number.
- [ ] `setpoint`: the five refusals in the order of [`setpoint`](#setpoint), otherwise followed at once and answered `setpoint` with `setpoint_w` equal to `power_w`; a later setpoint replaces the earlier one and its `until`; a refusal leaves a running setpoint as it is.
- [ ] Refuses a setpoint with no heartbeat held, one whose heartbeat is more than 300 seconds old, one whose `until` is more than 86400 seconds ahead, and one beyond its own maximum charge or discharge power.
- [ ] `stop`: returns to its own control and answers `stop` with `"setpoint_w": null`, also with no setpoint running and while unsynced.
- [ ] At a state-of-charge limit, or held back by its own protection, carries what it can and keeps the setpoint, with no state message.
- [ ] Returns to its own control with `until_passed`, `heartbeat_timeout` and `time_not_synced` within 5 seconds after the rule holds, never before, with `"setpoint_w": null` and no `id`; `heartbeat_timeout` when both of the first two hold.
- [ ] Publishes `local_override` when it leaves a setpoint by anything other than this profile.
- [ ] Starts under its own control, stores no setpoint, and publishes `boot`, with `no_config` when it holds no interval, and nothing else.
- [ ] Unsynced: no telemetry, state with `"ts": null`, heartbeats change nothing, every setpoint refused with `time_not_synced` echoing its `id`, `stop` and `config` carried out.
- [ ] Should: an inverter or battery controller timeout that returns the battery to its own control if the firmware stops.
