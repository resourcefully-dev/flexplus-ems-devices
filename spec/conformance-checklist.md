# Conformance checklist

> Part of [the FLEX+ MQTT profile, version 1](README.md).

Every device checks Connection, Every message, Telemetry, Live view, Info message and Error
reports, and one that takes firmware updates checks Updates. A meter also checks Commands, Fallback and, without a switch, A device without a
switch. A meter that measures several circuits checks Channels as well. A storage device checks
Storage device instead of Commands, Fallback and A device without a switch.

Connection

- [ ] Connects with MQTT 3.1.1 over mutual TLS to `endpoint` from `thing.json` on port 8883, verifying the server against `AmazonRootCA1.pem`.
- [ ] Client id is the thing name; no username, password or Last Will.
- [ ] Publishes only on `<thing>/ems/telemetry`, `<thing>/ems/state`, `<thing>/ems/live` and `<thing>/ems/info`; retains only on `<thing>/ems/state`.
- [ ] Subscribes to `<thing>/ems/cmd` at QoS 1, and again after every reconnect.
- [ ] Republishes its last state other than a `device_error`, retained, after every reconnect, and then publishes its info if it sends one.

Every message

- [ ] Is one JSON object with `"v": 1` as a JSON integer.
- [ ] Carries no key this specification does not name for it.
- [ ] Writes the values [JSON integers](common-rules.md#json-integers) lists as JSON integers, also when its JSON library holds numbers as floats.

Telemetry

- [ ] Sends `ts`, `energy_import_wh`, `energy_export_wh` and `power_w` in every report; counters never null. A meter with channels sends the channel form of [Channels](common-rules.md#channels) instead, and checks Channels below.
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
- [ ] Sends `v`, `ts` and `power_w` in every live message, optional keys only from the [Live messages](common-rules.md#live-messages) table and only with a value, power signed consumption positive. A meter with channels sends `power_w_<key>` for at least one channel instead.
- [ ] Ends a running watch when its clock loses sync, and starts again only on a new `watch`.

Info message

- [ ] May, and a meter with channels must: publishes its info on `<thing>/ems/info` at QoS 1, not retained, with `v`, `ts` as a JSON integer or `null` while unsynced, and no key outside the [info message](common-rules.md#the-info-message) table.
- [ ] `model` and `fw`, when sent, are each 1 to 32 characters without control characters.
- [ ] Sends its info after its start state messages, after the state it republishes on every reconnect, right after every `config` answer (also when the interval did not change, never after `bad_config`), and when its content changes.

Channels

- [ ] Uses channel keys of 1 to 8 lower-case letters and digits starting with a letter, never `l1`, `l2` or `l3`, and has at most 16 channels.
- [ ] Declares every channel in its info as `name_<key>`, 1 to 32 characters without control characters, and reports no channel its newest info does not name.
- [ ] Sends `energy_import_wh_<key>`, `energy_export_wh_<key>` and `power_w_<key>` for each channel in a report, counters never null, and besides `v` and `ts` nothing else: no totals, no phase keys.
- [ ] Computes `power_w_<key>` from that channel's counters, null in the cases of [The averages](common-rules.md#the-averages) and when the previous report left the channel out.
- [ ] Leaves a channel it cannot read out of the report, and sends no report when it can read none.
- [ ] Keeps a key with one circuit for the life of the device: a renamed circuit keeps its key, a clamp moved to another circuit gets a key never used before, and a retired key is not used again.
- [ ] Keeps each channel's counters under its key across a restart and a firmware update.
- [ ] Sends live messages in the channel form: `power_w_<key>` for at least one channel, optional `voltage_v_<key>`, `current_a_<key>` and `power_factor_<key>` only with that channel's power, and no unsuffixed `power_w` or phase key.

Commands

- [ ] Handles messages in the order of [Commands](common-rules.md#commands): not an object or bad `id` gives `bad_command` without an id; unknown `type` gives `bad_command`; `heartbeat`, `config`, `rules` and `watch` are handled with or without rules.
- [ ] Echoes a command's `id` in its answer, and sends no `id` otherwise.
- [ ] Ignores unknown fields in a command.
- [ ] `config`: allowed intervals only, otherwise `bad_config`; stored across restarts; switch untouched; its info, if it sends one, right after the `config` answer.
- [ ] `rules`: checks the five in order, each for a whole number and then its range, answering the first failure; `bad_command` or `rules_above_ceiling` with `field`; stored across restarts; answer carries `rules` as JSON integers.
- [ ] `rules` moving `switch_id` while reduced: releases the old switch and ends the reduction, which counts for `min_gap_minutes` and the daily cap; the `rules` answer is the only message.
- [ ] `heartbeat`: no answer when valid, with or without an `id`; counts from `min(ts, device clock)`; ignored while unsynced; `bad_command` when `ts` is not a number.
- [ ] `reduce`: `no_rules` without rules, then the six refusals in order, otherwise `reduce`; an extension keeps the start.
- [ ] `release`: `no_rules` without rules, otherwise released and `release`.
- [ ] Answers within a few seconds, well inside FLEX+'s 60.

Error reports

- [ ] May: sends `device_error` only on its own, never with an `id`, with `reduced`, or a storage device's `setpoint_w`, as held, `where` and `error` each absent or a string of at most 80 characters, and at most one in any 60 seconds.

Updates

- [ ] May: takes `update`. A device that does not answers it `bad_command`, as any unknown `type`.
- [ ] Refuses an `update` with `bad_update` when it has no `id`, when `url` is not a string of at most 512 characters starting with `https://` or `md5` is not 32 lower-case hexadecimal digits, then with `busy` while reduced, while following a setpoint or while an earlier update is being fetched.
- [ ] Answers a valid `update` with `update` at once, before it fetches the firmware.
- [ ] Installs only a firmware whose MD5 is the command's.
- [ ] From the new firmware: its start states, then `updated` with the `update` command's `id`, then its info if it sends one.
- [ ] Says `update_failed` with the `update` command's `id` when the update did not end in new firmware, after its start states when it restarted on the way.
- [ ] Keeps the old firmware until the new one has connected to the broker, and returns to it when the new one has not within 10 minutes of its start.
- [ ] Keeps the interval, the rules, the counters and the day's count across an update.

Fallback

- [ ] Releases with `until_passed`, `max_duration`, `daily_cap` and `heartbeat_timeout` within 5 seconds after the rule holds, never before; when several hold, picks the reason as [Fallback](meters-and-switches.md#fallback) rule 8 orders them.
- [ ] Refuses a reduce within `min_gap_minutes` of the last reduction's end with `min_gap`.
- [ ] Starts released, and publishes `boot` or `no_rules` (with `no_config` when it holds no interval) and no other state message, also when it stopped while reduced; its info, if it sends one, follows them.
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
- [ ] Sends no storage key in a live message, and no channel key or `name_<key>` anywhere.
- [ ] Sends `setpoint_w` in every state message, a JSON integer or `null`, and never `reduced`, `rules` or `field`.
- [ ] Handles messages in the order of [Commands](common-rules.md#commands): `heartbeat`, `config` and `watch` as any device; `setpoint` and `stop` as this specification says; `rules`, `reduce` and `release` answered `no_switch`; any other `type` `bad_command`.
- [ ] Echoes a command's `id` in its answer and sends no `id` otherwise; ignores unknown fields in a command; answers within a few seconds, well inside FLEX+'s 60.
- [ ] `config`: allowed intervals only, otherwise `bad_config`; stored across restarts; setpoint untouched; its info, if it sends one, right after the `config` answer.
- [ ] `heartbeat`: no answer when valid; counts from `min(ts, device clock)`; ignored while unsynced; `bad_command` when `ts` is not a number.
- [ ] `setpoint`: the five refusals in the order of [`setpoint`](storage-devices.md#setpoint), otherwise followed at once and answered `setpoint` with `setpoint_w` equal to `power_w`; a later setpoint replaces the earlier one and its `until`; a refusal leaves a running setpoint as it is.
- [ ] Refuses a setpoint with no heartbeat held, one whose heartbeat is more than 300 seconds old, one whose `until` is more than 86400 seconds ahead, and one beyond its own maximum charge or discharge power.
- [ ] `stop`: returns to its own control and answers `stop` with `"setpoint_w": null`, also with no setpoint running and while unsynced.
- [ ] At a state-of-charge limit, or held back by its own protection, carries what it can and keeps the setpoint, with no state message.
- [ ] Returns to its own control with `until_passed`, `heartbeat_timeout` and `time_not_synced` within 5 seconds after the rule holds, never before, with `"setpoint_w": null` and no `id`; `heartbeat_timeout` when both of the first two hold.
- [ ] Publishes `local_override` when it leaves a setpoint by anything other than this profile.
- [ ] Starts under its own control, stores no setpoint, and publishes `boot`, with `no_config` when it holds no interval, and no other state message; its info, if it sends one, follows them.
- [ ] Unsynced: no telemetry, state with `"ts": null`, heartbeats change nothing, every setpoint refused with `time_not_synced` echoing its `id`, `stop` and `config` carried out.
- [ ] Should: an inverter or battery controller timeout that returns the battery to its own control if the firmware stops.
