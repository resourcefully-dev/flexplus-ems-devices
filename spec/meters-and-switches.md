# Meters and switches

> Part of [the FLEX+ MQTT profile, version 1](README.md). This chapter is a meter's, with or without one on/off switch: the relay rules and their ceilings, the commands `rules`, `reduce` and `release`, the fallback, a lost clock, what the device stores, a meter without a switch, and worked examples, one of them a meter with channels. It builds on [Common rules](common-rules.md).

## Relay rules and ceilings

This section is a meter's. A storage device gets no rules; its ceilings are fixed by this specification
([Storage ceilings](storage-devices.md#storage-ceilings)).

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

## `rules`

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

## `reduce`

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

## `release`

The device switches to released, if it was not already, and answers `release`. When it was
reduced, the reduction ends now, which is when the next `min_gap_minutes` starts counting.

## Fallback

These rules are a meter's. A storage device returns to its own control by
[Storage fallback](storage-devices.md#storage-fallback).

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
   [`heartbeat`](common-rules.md#heartbeat).
5. **Minimum gap.** While released, a reduce less than `min_gap_minutes` × 60 seconds after the
   last reduction ended is refused with `min_gap`. This rule refuses; it never releases.
6. **Start.** Every start of the device, a power cut and a firmware restart included, leaves the
   switch released. Then the device publishes `boot` if it holds valid rules, `no_rules` if
   not, and `no_config` as well if it holds no valid interval. All have `"reduced": false`.
   Its info message, if it sends one, follows them.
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

This section is a meter's. [A storage device without a synced clock](storage-devices.md#a-storage-device-without-a-synced-clock)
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
| Telemetry | Sends none. Report times pass untaken; once synced it reports from the next multiple, with averages over the whole gap ([When the device reports](common-rules.md#when-the-device-reports), rule 6) |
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

This section is a meter's. [A storage device at start](storage-devices.md#a-storage-device-at-start) is a storage
device's.

A device stores these so they survive a restart. Nothing else needs storing, except by a
device that counts energy itself: it keeps its counters, and a meter with channels keeps each
channel's under the channel's key ([Channel keys](common-rules.md#channel-keys)).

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
   nothing about them; its start state messages are only those steps 2 and 3 name;
5. publishes its info message, if it sends one, after those state messages
   ([The info message](common-rules.md#the-info-message)). A meter with channels always sends
   one.

A device fresh from the vendor holds none of these, so its first messages are `no_rules` and
`no_config`, its daily count is zero, and no earlier reduction holds back its first reduce. When FLEX+ registers it, FLEX+ sends a `config`, and the device's info follows its answer; FLEX+ dropped the info it sent at start, before it was registered. A device that is never linked as
an actuator never gets rules and answers every `reduce` and `release` with `no_rules`, which is
right for a meter nobody steers.

## A device without a switch

This section is about a meter without a switch. A storage device has no switch either, and
answers these commands as [`rules`, `reduce` and `release` on a storage device](storage-devices.md#rules-reduce-and-release-on-a-storage-device)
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
reports. Its info message is no state message and is sent as for any device.

## Worked example

A meter with one switch, thing name `acme-em-0042`, reporting every 300 seconds. All times are
on 2026-12-07, UTC. Messages from the device are on `acme-em-0042/ems/telemetry`,
`acme-em-0042/ems/state` or, for the info message, `acme-em-0042/ems/info`; commands from FLEX+
are on `acme-em-0042/ems/cmd`.

**08:57:42, the device starts fresh.** It holds no rules and no interval. Its info follows the
two state messages. Nobody has registered the device yet, so FLEX+ drops all three.

```json
{"v":1,"reduced":false,"reason":"no_rules","ts":1796633862}
{"v":1,"reduced":false,"reason":"no_config","ts":1796633862}
{"v":1,"ts":1796633862,"model":"acme-em","fw":"1.4.2"}
```

**08:58:30, a person registers it in FLEX+,** which sends the interval. The device stores it,
answers, and sends its info again: this is the one FLEX+ keeps.

```json
{"type":"config","id":"6f1c2a4e-8b3d-4c5f-9e7a-0d1b2c3d4e5f","report_interval_seconds":300}
{"v":1,"reduced":false,"reason":"config","ts":1796633910,"id":"6f1c2a4e-8b3d-4c5f-9e7a-0d1b2c3d4e5f"}
{"v":1,"ts":1796633910,"model":"acme-em","fw":"1.4.2"}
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

## Worked example: a meter with channels

A board with three current clamps and no switch, thing name `acme-ct-0003`, reporting every 300
seconds. Its clamps measure three separate circuits, so it reports channels: `c1` is the heat
pump, `c2` the car charger and `c3` the workshop. All times are on 2026-12-07, UTC.

**10:02:10, the board starts.** It holds an interval from an earlier `config` and no rules. Its
info, on `acme-ct-0003/ems/info`, follows the start state and declares the three channels.

```json
{"v":1,"reduced":false,"reason":"no_rules","ts":1796637730}
{"v":1,"ts":1796637730,"model":"acme-ct","fw":"2.0.0","name_c1":"Heat pump","name_c2":"Car charger","name_c3":"Workshop"}
```

**10:05:00, the first report.** No previous report, so every average is null. There are no
totals: the board does not know whether one circuit lies inside another.

```json
{"v":1,"ts":1796637900,
 "energy_import_wh_c1":812300.0,"energy_export_wh_c1":0,"power_w_c1":null,
 "energy_import_wh_c2":95410.0,"energy_export_wh_c2":0,"power_w_c2":null,
 "energy_import_wh_c3":20655.5,"energy_export_wh_c3":0,"power_w_c3":null}
```

**10:10:00.** The heat pump took 150 Wh in 300 seconds, which is 1800 W; the car charger 600 Wh,
7200 W; the workshop 10 Wh, 120 W.

```json
{"v":1,"ts":1796638200,
 "energy_import_wh_c1":812450.0,"energy_export_wh_c1":0,"power_w_c1":1800.0,
 "energy_import_wh_c2":96010.0,"energy_export_wh_c2":0,"power_w_c2":7200.0,
 "energy_import_wh_c3":20665.5,"energy_export_wh_c3":0,"power_w_c3":120.0}
```

**10:15:00, the board cannot read clamp 3.** It leaves `c3` out and reports the other two.
FLEX+ accepts the report.

```json
{"v":1,"ts":1796638500,
 "energy_import_wh_c1":812600.0,"energy_export_wh_c1":0,"power_w_c1":1800.0,
 "energy_import_wh_c2":96610.0,"energy_export_wh_c2":0,"power_w_c2":7200.0}
```

**10:20:00, clamp 3 reads again.** Its counter still holds the energy of the interval it
missed. Its average is null, because the previous report left the channel out, and counts again
from the next report.

```json
{"v":1,"ts":1796638800,
 "energy_import_wh_c1":812750.0,"energy_export_wh_c1":0,"power_w_c1":1800.0,
 "energy_import_wh_c2":97210.0,"energy_export_wh_c2":0,"power_w_c2":7200.0,
 "energy_import_wh_c3":20685.5,"energy_export_wh_c3":0,"power_w_c3":null}
```

**10:21:00, the owner opens the board's live readings.** FLEX+ sends one watch for the whole
board, and the board publishes the channel form on `acme-ct-0003/ems/live`.

```json
{"type":"watch","seconds":60,"id":"live-4c1e7a90-5b2d-4f3a-8e6c-0a9b8c7d6e5f"}
{"v":1,"ts":1796638862,"power_w_c1":1795.4,"power_w_c2":7204.0,"power_w_c3":118.2}
```

**10:30:00, the owner changes the interval to 60 seconds.** The board answers and sends its info
right after the answer, as after every `config` it carries out.

```json
{"type":"config","id":"3a5c7e91-2b4d-4f6a-8c0e-1d2f3a4b5c6d","report_interval_seconds":60}
{"v":1,"reduced":false,"reason":"config","ts":1796639400,"id":"3a5c7e91-2b4d-4f6a-8c0e-1d2f3a4b5c6d"}
{"v":1,"ts":1796639400,"model":"acme-ct","fw":"2.0.0","name_c1":"Heat pump","name_c2":"Car charger","name_c3":"Workshop"}
```

**Later, the installer moves clamp 3 from the workshop to a boiler.** The key `c3` stays the
workshop's for the life of the board, so the boiler gets a key the board has never used, `c4`.
The board sends a new info without `c3` and reports `c1`, `c2` and `c4` from then on. In FLEX+
the workshop's readings stay under `c3`, and the boiler's channel starts empty.

```json
{"v":1,"ts":1796725800,"model":"acme-ct","fw":"2.0.0","name_c1":"Heat pump","name_c2":"Car charger","name_c4":"Boiler"}
```
