# Storage devices

> Part of [the FLEX+ MQTT profile, version 1](README.md). This chapter is a storage device's, a battery for example. It builds on [Common rules](common-rules.md).

A storage device is a battery, or another store of electrical energy, that meters its own power
where it connects to the site. FLEX+ registers it as a battery, never as a meter: on the
**Devices** page of a project a person chooses **Add device** and the device kind "FLEX+ MQTT
battery", which registers it, issues its identity and sends it a `config` as for a meter. The
most power FLEX+ may ask of it, **Maximum setpoint (kW)**, is given afterwards, when the person
links it to a battery asset with **Add sensor**, together with the silence alarm. FLEX+ stores
its readings as the battery's and does not add them to the hub's quarter-hour totals, which come
from meters.

A storage device has no switch and is never linked as an actuator. FLEX+ sends it `config`,
`watch`, `heartbeat`, `setpoint` and `stop`, and never `rules`, `reduce` or `release`. Under
FLEX+'s control it follows a setpoint; otherwise it is under its own control.

These hold for a storage device as for a meter: [Identity and connection](common-rules.md#identity-and-connection),
except how it is registered, which the first paragraph of this chapter says,
[Receiving and keeping the bundle](common-rules.md#receiving-and-keeping-the-bundle), [Topics](common-rules.md#topics),
[Messages in general](common-rules.md#messages-in-general), [Telemetry](common-rules.md#telemetry), [Live view](common-rules.md#live-view),
the commands [`heartbeat`](common-rules.md#heartbeat), [`config`](common-rules.md#config) and [`watch`](common-rules.md#watch),
[State messages](common-rules.md#state-messages) and [Error reports](common-rules.md#error-reports).
[The info message](common-rules.md#the-info-message) holds too, with `model` and `fw` only: a
storage device has no [channels](common-rules.md#channels), sends no channel key in a report or
a live message and no `name_<key>` in its info. For a storage device
this chapter takes the place of [Relay rules and ceilings](meters-and-switches.md#relay-rules-and-ceilings),
[`rules`](meters-and-switches.md#rules), [`reduce`](meters-and-switches.md#reduce), [`release`](meters-and-switches.md#release), [Fallback](meters-and-switches.md#fallback),
[When the clock is not synced](meters-and-switches.md#when-the-clock-is-not-synced),
[Start and stored settings](meters-and-switches.md#start-and-stored-settings) and
[A device without a switch](meters-and-switches.md#a-device-without-a-switch).

## Storage telemetry

A storage device's report holds every key of [Telemetry](common-rules.md#telemetry), under the same rules, and
the three keys below. It measures its power and counters where it connects to the site, on the
grid's side of its inverter:

- `energy_import_wh` counts the energy charged and `energy_export_wh` the energy discharged.
  Both are counters as [The counters](common-rules.md#the-counters) defines them: they only grow, and are never
  reset or sent as `null`.
- `power_w` is the average from the counters as [The averages](common-rules.md#the-averages) defines it, so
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

A storage device's live messages are a meter's ([Live messages](common-rules.md#live-messages)): `power_w` now,
charging positive, and the phase keys it can read. A live message carries no storage key.

## `setpoint`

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

## `stop`

```json
{"type":"stop","id":"<id>"}
```

The device returns to its own control if it followed a setpoint, and answers `stop` with
`"setpoint_w": null`. Under its own control already, it answers `stop` all the same, so FLEX+
can always end what it believes is running. A `stop` is carried out with the clock synced or
not, and with or without a heartbeat held.

## Storage ceilings

These ceilings are fixed by this specification and held by the device in its firmware. FLEX+ cannot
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
settings. FLEX+ does not know them; the maximum setpoint a person gives in FLEX+ when linking
the battery only bounds what FLEX+ sends.

At its state-of-charge limits the device holds 0 W and keeps the setpoint. While it follows a
setpoint with a positive `power_w` and is full, or one with a negative `power_w` and is empty,
by its own limits of full and empty, it neither charges nor discharges. `setpoint_w` stays the
setpoint, this is not a return to its own control, and the device sends no state message for
it. It follows `power_w` again as soon as it can. The same holds when the device's own
protection, such as a temperature or cell-voltage limit, lets it carry less than `power_w`: it
carries what it may, keeps the setpoint and sends no state message.

## Storage fallback

The device returns to its own control on its own, without FLEX+, by these rules. "Return on a
rule" means: stop following the setpoint, run under its own control, and publish a state with
`"setpoint_w": null`, the reason named and no `id`.

1. **`until`.** While following a setpoint, when the device clock reaches `until`, return with
   `until_passed`.
2. **Heartbeat.** While following a setpoint, when the device clock minus the heartbeat time is
   more than 300 seconds, return with `heartbeat_timeout`. With a heartbeat time of 1000, the
   rule does not hold at 1300 and holds from 1301, so by rule 6 the device returns between 1301
   and 1306. The heartbeat time is set as under [`heartbeat`](common-rules.md#heartbeat).
3. **Clock lost.** While following a setpoint, when the device clock stops being synced, return
   with `time_not_synced` and `"ts": null`, at the latest at the next check of rule 6. Rules 1
   and 2 are measured on the clock, so this rule comes before them. See
   [A storage device without a synced clock](#a-storage-device-without-a-synced-clock).
4. **Start.** Every start of the device, a power cut and a firmware restart included, leaves it
   under its own control. A setpoint is not stored across a restart. The device publishes
   `boot`, and `no_config` as well if it holds no valid interval, both with
   `"setpoint_w": null`. Its info message, if it sends one, follows them.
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

## A storage device without a synced clock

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
| Telemetry | Sends none, as a meter ([When the clock is not synced](meters-and-switches.md#when-the-clock-is-not-synced)) |
| State messages | Sends them as usual, with `"ts": null` |
| `heartbeat` | Changes nothing and gets no answer. One with a `ts` that is not a number is still `bad_command` |
| `setpoint` | Refuses every one with `time_not_synced`, echoing its `id`, before any other check |
| Live messages and `watch` | As a meter: no live messages, every `watch` refused with `time_not_synced` |
| `stop`, `config` | Carries them out and answers as usual |
| `rules`, `reduce`, `release` | Answers `no_switch` |

Once synced, the device follows a setpoint again only on a new `setpoint`, checked as any other.

## A storage device at start

A storage device stores one thing so that it survives a restart: the reporting interval, written
when it accepts a `config`. It stores no rules, no daily count and no setpoint.

At start the device:

1. is under its own control (fallback rule 4) and publishes `boot`;
2. reads its stored interval; when it is valid, reports on its multiples once the clock is
   synced; when there is none or it is not one of the ten allowed values, publishes `no_config`
   and reports nothing until a `config` arrives;
3. publishes its info message, if it sends one, after those state messages;
4. holds no heartbeat time, so it refuses every `setpoint` with `no_heartbeat` until a heartbeat
   arrives.

A storage device fresh from the vendor therefore publishes `boot` and `no_config`, and then its
info if it sends one. When FLEX+ registers it, FLEX+ sends a `config`, and the device's info
follows its answer.

## `rules`, `reduce` and `release` on a storage device

FLEX+ never sends these to a storage device. When one arrives all the same, the device answers
`no_switch`, echoing the command's `id`, checks none of its fields and changes nothing. It does
so with the clock synced or not. A storage device never sends `no_rules`, `rules`,
`rules_above_ceiling`, `reduce`, `release`, `min_gap`, `max_duration`, `daily_cap` or
`switch_off`, and never a `reduced` key.

## Worked example

A battery, thing name `acme-bat-0007`, reporting every 300 seconds, with 10000 Wh usable and
its own maximums of 5000 W charging and 5000 W discharging. Once registered it is linked to its
battery asset in FLEX+ with a maximum setpoint of 6 kW. All times are on 2026-12-07, UTC; topics
are as in the meter's example, under `acme-bat-0007/`.

**09:58:10, the device starts fresh,** under its own control, with no interval. This vendor's
firmware sends an info message, which follows the state messages. Nobody has registered the
device yet, so FLEX+ drops all three.

```json
{"v":1,"setpoint_w":null,"reason":"boot","ts":1796637490}
{"v":1,"setpoint_w":null,"reason":"no_config","ts":1796637490}
{"v":1,"ts":1796637490,"model":"acme-bat-10","fw":"3.1.0"}
```

**09:59:00, a person registers it in FLEX+,** which sends the interval. The info after the
answer is the one FLEX+ keeps. The person then links the battery to its asset.

```json
{"type":"config","id":"2c7e9a4b-6d1f-4b3a-8e5c-1f2a3b4c5d6e","report_interval_seconds":300}
{"v":1,"setpoint_w":null,"reason":"config","ts":1796637540,"id":"2c7e9a4b-6d1f-4b3a-8e5c-1f2a3b4c5d6e"}
{"v":1,"ts":1796637540,"model":"acme-bat-10","fw":"3.1.0"}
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
allows it, within the 6 kW it was linked with, but the device's own maximum discharge is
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
