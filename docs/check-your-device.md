# Check your device before it connects to FLEX+

FLEX+ has no test environment for outside devices: the first broker your device meets at FLEX+
is production. This page is how you check a device, or a device script, on your own computer
first. You run a broker locally, point the device at it, watch what it publishes and play
FLEX+'s part by hand.

It needs no FLEX+ account and no certificate.

> **Conformance checker: not available yet.**
> A tool that runs these checks for you, and tells you which rule of the profile a device
> breaks, will come in a later release of this repository. Until then the checks below are done
> by hand, against the [conformance checklist](../spec/conformance-checklist.md).

## 1. Run a local broker

Any MQTT broker will do. With [Mosquitto](https://mosquitto.org/) installed, save this as
`local-broker.conf`:

```
listener 1883
allow_anonymous true
```

and start it:

```sh
mosquitto -c local-broker.conf -v
```

The two lines matter: without them Mosquitto 2 only listens to the computer it runs on, and a
device on your network cannot reach it. This broker has no password and no TLS, so run it on a
network you trust and stop it when you are done.

## 2. Point the device at it

Set the device's MQTT server to your computer's address and port 1883, without TLS. Keep the
client id and the topic prefix as they will be at FLEX+: the device id you will register,
written `<thing>` below.

The device still needs the time. It sets its clock from a time source such as NTP, so it needs
a network that reaches one.

## 3. Watch its topics

In a second terminal:

```sh
mosquitto_sub -h localhost -t '<thing>/#' -v
```

Every message the device publishes shows up here with its topic.

Look for these first:

- **At start**, on `<thing>/ems/state`: a meter publishes `no_rules` (or `boot` once it holds
  rules), a battery `boot`. A device that holds no reporting interval also publishes
  `no_config`, and reports nothing yet.
- **After those start states**, on `<thing>/ems/info`: the
  [info message](../spec/common-rules.md#the-info-message), from a meter with channels and from
  any other device that sends one. It is not retained. It names every channel the device will
  report: `"name_c1":"Heat pump"` and so on.
- **Nothing on any other topic.** At FLEX+, a publish outside `<thing>/` gets the device
  disconnected. A local broker lets it pass, so check by eye.
- **`"v": 1` in every message**, as a JSON integer: not `"1"`, not `1.0`.

## 4. Play FLEX+'s part

FLEX+ sends commands on `<thing>/ems/cmd`. Send them yourself from a third terminal, and watch
the answer arrive on `<thing>/ems/state`. Times are unix seconds: `date +%s` prints the current
one.

**Give it a reporting interval**, as FLEX+ does when you register the device:

```sh
mosquitto_pub -h localhost -q 1 -t '<thing>/ems/cmd' -m '{"type":"config","id":"test-1","report_interval_seconds":60}'
```

The device answers with the reason `config` and the same `id`. A device that sends an info
message sends it again right after this answer, also when the interval is the one it held
already. This one matters most: FLEX+ drops an info message that arrives before the device is
registered, and registering is what sends the `config`.

Its first report comes on `<thing>/ems/telemetry` at the next whole minute of its clock, with
`power_w` as `null`; from the second report on, `power_w` is a number. A meter with channels
sends the same three keys per channel instead, `power_w_c1`, `energy_import_wh_c1` and
`energy_export_wh_c1` for a channel with the key `c1`, and no total.

**Ask for the live view**, as FLEX+ does while someone watches:

```sh
mosquitto_pub -h localhost -q 1 -t '<thing>/ems/cmd' -m '{"type":"watch","seconds":30,"id":"live-test-1"}'
```

The device sends no state message. It publishes on `<thing>/ems/live` every 2 seconds for 30
seconds, then stops. A meter with channels sends `power_w_<key>` for at least one channel, with
`voltage_v_<key>`, `current_a_<key>` and `power_factor_<key>` where it can read them, and no
`power_w` without a key.

**A meter with a switch.** Send it its rules, a heartbeat, a reduce and a release. Use the
switch id the device has: `0` for a device with one switch, `100` for a Shelly Pro 3EM with the
Switch add-on.

```sh
mosquitto_pub -h localhost -q 1 -t '<thing>/ems/cmd' -m '{"type":"rules","id":"test-2","max_reduce_minutes":30,"min_gap_minutes":5,"daily_cap_minutes":240,"heartbeat_timeout_minutes":3,"switch_id":0}'
mosquitto_pub -h localhost -q 1 -t '<thing>/ems/cmd' -m "{\"type\":\"heartbeat\",\"ts\":$(date +%s)}"
mosquitto_pub -h localhost -q 1 -t '<thing>/ems/cmd' -m "{\"type\":\"reduce\",\"id\":\"test-3\",\"until\":$(($(date +%s) + 300))}"
mosquitto_pub -h localhost -q 1 -t '<thing>/ems/cmd' -m '{"type":"release","id":"test-4"}'
```

The answers are `rules` with the five values in force, nothing for the heartbeat, `reduce` with
`"reduced": true`, and `release` with `"reduced": false`. Then leave out the release and send
no more heartbeats: the device has to release on its own, with `heartbeat_timeout` after three
minutes without one, or `until_passed` when `until` comes first. A reduce without a heartbeat
before it is refused with `no_heartbeat`, and a second reduce within five minutes of the last
release with `min_gap`.

**A battery.** Send it a heartbeat, a setpoint and a stop:

```sh
mosquitto_pub -h localhost -q 1 -t '<thing>/ems/cmd' -m "{\"type\":\"heartbeat\",\"ts\":$(date +%s)}"
mosquitto_pub -h localhost -q 1 -t '<thing>/ems/cmd' -m "{\"type\":\"setpoint\",\"id\":\"test-5\",\"power_w\":1000,\"until\":$(($(date +%s) + 600))}"
mosquitto_pub -h localhost -q 1 -t '<thing>/ems/cmd' -m '{"type":"stop","id":"test-6"}'
```

The answers are `setpoint` with `"setpoint_w": 1000`, and `stop` with `"setpoint_w": null`.
Leave out the stop and the heartbeats, and the battery has to return to its own control with
`heartbeat_timeout` after five minutes.

The full exchanges, with every message, are the worked examples of the profile: for
[a meter with a switch](../spec/meters-and-switches.md#worked-example) and for
[a battery](../spec/storage-devices.md#worked-example).

## 5. Check what FLEX+ would reject

FLEX+ rejects a whole message, and keeps none of it, for mistakes a local broker never notices.
Read a few of your device's messages against this list.

Telemetry is rejected when:

- `v` is missing or is not the integer `1`;
- `ts` is missing or is not a JSON integer (`1796634000.0` is rejected);
- `power_w`, `energy_import_wh` or `energy_export_wh` is missing, or one of the two counters is
  `null`;
- a value is neither a number nor `null`;
- it carries a key the profile does not name: a field name of your own, or `online`;
- a battery's report lacks `soc_pct`, `capacity_wh` or `stored_energy_wh`, or a meter's report
  carries one of them;
- a report with channels carries anything besides `v`, `ts` and the three keys of each channel:
  a total, a phase key such as `power_w_l1`, or a channel with only one or two of its keys;
- it reports a channel that the device's newest info message does not name.

An info message is rejected when:

- `v` is missing or is not the integer `1`, or `ts` is neither a JSON integer nor `null`;
- it carries a key other than `v`, `ts`, `model`, `fw` and `name_<key>`;
- a channel key is not 1 to 8 lower-case letters and digits starting with a letter, or is `l1`,
  `l2` or `l3`: `name_l1` and `name_C1` both reject the message;
- `model`, `fw` or a name is not text of 1 to 32 characters, or holds a control character;
- it names more than 16 channels.

A rejected info message declares nothing, so the reports that name its channels are rejected
with it.

A state message is rejected when:

- `v` is missing or is not the integer `1`;
- `reason` is not one the device's kind sends;
- it carries an `id` with a reason that is never an answer, such as `boot`.

The complete lists are in the profile, under
[What FLEX+ does with a report](../spec/common-rules.md#what-flex-does-with-a-report) and
[Reasons](../spec/common-rules.md#reasons).

## 6. Go through the checklist

The [conformance checklist](../spec/conformance-checklist.md) holds every must of the profile as
a list to tick off. The points a quick test tends to skip:

- restart the device while it is reduced: it has to start released;
- take the time source away: no telemetry, and a reduction or setpoint ends with
  `time_not_synced`;
- disconnect and reconnect the broker: the device subscribes again and republishes its last
  state, and after it its info message;
- for a meter with channels: take one channel's sensor away. That channel is left out of the
  next report and the others go on; when it is back, its first report has `null` power.

## What a local broker cannot show

- **The certificate and TLS.** [Connect to FLEX+](connect-to-flexplus.md#try-the-bundle-from-a-computer)
  has a check for the bundle itself.
- **The broker's rules.** FLEX+'s broker disconnects a device that publishes outside its
  topics, retains on a topic other than `<thing>/ems/state`, its info message included, or
  subscribes with a wildcard.
- **What FLEX+ stores.** That shows in the FLEX+ app once the device is registered and
  connected: [Check it works](check-it-works.md).
