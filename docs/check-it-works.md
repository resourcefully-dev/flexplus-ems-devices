# Check that it works

The device is [registered](register-in-flexplus.md) and [connected](connect-to-flexplus.md).
This page says where to look in the FLEX+ app, what you should see, and what the common
failures look like.

## Where to look

Open the project and choose **Devices**, then the device. Its own page shows it whether or not
it is linked to an asset yet:

| On the page | What it tells you |
|---|---|
| **Last seen** | When FLEX+ last accepted a message from the device, a report or a state. "Never" until the first one. A message FLEX+ rejects does not count, and neither does an info message |
| **Last state** | The last state message the device sent, in words: "Started, relay released", "Reporting interval stored", "No constraints on device" and so on |
| **Status** | **Waiting for data** until the first message. **Online** while a message arrived within two reporting intervals. **Silent** after that |

Below them are the device's latest readings, its **Live** view, its channels if it has any, its
reporting interval with **Send interval again**, and its identity. An asset the device is linked
to shows the same device under **Sensors**.

A device with channels has a row per channel under **Channels**, each with its own readings and
its own status: a channel is judged on the reports that carry it.

## What you should see, in order

1. **Shortly after connecting**, **Last seen** shows a time and **Last state** shows how
   the device started. For a meter that is not linked as an actuator, "No constraints on
   device" is the normal state.
2. **At the next multiple of the reporting interval** on the device's clock, the first report
   arrives. A five-minute device reports at :00, :05, :10 and so on, so this can take up to
   one interval. Until then the readings say "No readings yet".
3. **The first report has no power**, only the energy counters. Power is the average since the
   previous report, and the first report has none before it. From the second report on, power
   is filled in.
4. **Status** turns **Online**.

## The live view

Choose **Live** on the device to open **Live readings**. FLEX+ asks the device to send what it
measures right now, every 2 seconds, and shows it: power, and per phase or per channel the
power, voltage, current and power factor the device can read. Nothing shown here is stored.

- "Waiting for the meter…" for more than a few seconds, then "The meter sent nothing": the
  device did not answer the `watch` command. Either it is not connected, it did not subscribe
  to `<thing>/ems/cmd`, or its clock is not set.
- The view stops by itself after five minutes. Choose **Live** to watch again.

The live view is the quickest check that commands reach the device and that it publishes: it
needs no waiting for a report.

## Common failures

### Nothing arrives: Last seen stays "Never"

In the order to check:

1. **The device id.** The id you registered has to be the device's MQTT client id and topic
   prefix, character for character. FLEX+ drops every message from an id it does not know, and
   says nothing.
2. **The connection.** See [the certificate is refused](#the-certificate-is-refused) below.
3. **The clock.** See [the clock is not set](#the-clock-is-not-set). The device's start state
   should still arrive without a clock, so a device with only this problem does show a
   **Last seen**.
4. **The messages are rejected.** See [wrong "v"](#wrong-v) and
   [a report is rejected](#a-report-is-rejected).
5. **It was registered after it started.** FLEX+ dropped what the device sent before. A device
   that says its state again after a reconnect shows up at the next one; otherwise restart it.

### Wrong "v"

Every message the device sends has to carry `"v": 1`, the profile version, as a JSON integer.
FLEX+ rejects a report or a state message whose `v` is missing or is anything else: `"1"`,
`1.0` and `true` are all refused. A rejected message is not stored and does not move
**Last seen**.

It looks like a device that is connected, publishes on the right topics, and still shows
"Never" in FLEX+. Read one of its messages on a [local broker](check-your-device.md) and look
at `v` first. A JSON library that writes every number as a float is the usual cause.

A device still running firmware or a script from before the profile sends no `v` at all, and
needs updating.

### The clock is not set

A device sends readings only while its clock is set from a time source, NTP for example. Every
report carries the time it is for, so a device without a clock sends none.

What you see: **Last seen** has a time, from the state the device sent when it started, but no
readings ever arrive and **Status** goes **Silent**. The live view shows nothing either, and a
reduction or a battery setpoint is refused with "Device clock not synced".

Check that the device's network lets it reach a time server. Some networks block NTP (UDP port
123); the device then needs a time server inside the network.

A clock that is set but wrong by months or years is a different failure: FLEX+ rejects each
report, because it keeps no readings for that time.

### The certificate is refused

The broker refuses the connection, or closes it right after it opens. From the device's side it
looks like a TLS or connection error, or a connection that drops every few seconds. In FLEX+,
**Last seen** stays "Never".

| Check | Why |
|---|---|
| The client id is the device id, exactly | The broker refuses any other client id for this certificate |
| `certificate.pem` and `private-key.pem` belong together | A key from another device, or from an earlier CSR, does not match the certificate |
| The device checks the broker against `AmazonRootCA1.pem` | With another CA list the device itself refuses the broker |
| The host is `endpoint` from `thing.json`, on port 8883, and the site's network lets it out | A blocked port looks like a refused certificate from the device's side |
| The identity was not revoked | A revoked certificate is refused for good. The device gets a new one under the same device id: on its page choose **Issue identity**, and put the new bundle on the device ([A new identity for the same device](register-in-flexplus.md#a-new-identity-for-the-same-device)) |
| No second device uses the same identity | Two connections with one client id throw each other out, in turns |
| The device publishes only under `<thing>/`, retains only `<thing>/ems/state` (so not its info message), and subscribes only to `<thing>/ems/cmd` | The broker disconnects a device that does otherwise. It connects, breaks the rule, is disconnected, and starts over |

[Connect to FLEX+](connect-to-flexplus.md#try-the-bundle-from-a-computer) has a command that
tries the bundle from a computer. When that connects and the device does not, the bundle is
fine and the device's settings are not.

### A report is rejected

The state arrives, so **Last seen** and **Last state** are filled, but no readings show up.
FLEX+ rejects a whole report when, among other things:

- it carries a key the profile does not name, such as a field name of your own or `online`;
- `ts` is not a JSON integer;
- `power_w` or one of the two energy counters is missing, or a counter is `null`;
- a battery's report lacks `soc_pct`, `capacity_wh` or `stored_energy_wh`;
- a report with channels also carries a total, a phase key or any other key: it holds only the
  three keys of each channel, with `v` and `ts`;
- a channel comes with only one or two of its three keys, or with a counter that is `null`;
- it reports a channel that the device's newest info message does not declare.

An info message is rejected whole as well, and then declares nothing: when it carries a key
other than `v`, `ts`, `model`, `fw` and `name_<key>`, when a channel key breaks its rule (1 to 8
lower-case letters and digits, starting with a letter, never `l1`, `l2` or `l3`), when a text is
empty, longer than 32 characters or holds a control character, or when it names more than 16
channels.

The full list is in the profile, under
[What FLEX+ does with a report](../spec/common-rules.md#what-flex-does-with-a-report).

### The board's Last seen moves, but its channels show nothing

The device is connected and reports, and FLEX+ rejects every report: the newest info message it
has from the device does not declare the channels the reports carry. Either FLEX+ has none,
because the device sent it before it was registered and never again, or the device has channels
now that it did not have then.

Make the device send its info message again. It does so right after it answers a `config`, so
choose [**Send interval again**](register-in-flexplus.md#send-the-interval-again) on the
device's page; a restart or a reconnect of the device does it too. The channels then appear
under **Channels**, and the next report is stored. If they still do not, the info message itself
is rejected: read it on a [local broker](check-your-device.md) against the list above.

### An asset linked to a device with channels shows nothing

The asset is linked to the device whole, and a device with channels sends no total. Remove that
sensor from the asset and [link the channel](register-in-flexplus.md#link-a-boards-channels)
that measures it.

### Last state reads "No reporting interval set"

The device started without a reporting interval, so it reports nothing yet. FLEX+ answers this
state by sending the interval you registered, and **Last state** then changes to "Reporting
interval stored". Give it a few minutes.

When it stays, the device is not taking the command: check that it subscribed to
`<thing>/ems/cmd`. You can also
[send the interval again](register-in-flexplus.md#send-the-interval-again) by hand.

### Last state reads "No constraints on device"

Normal for a meter that is not linked as an actuator: nobody steers it, and it refuses every
command to its switch. To let FLEX+ switch it,
[link it as an actuator](register-in-flexplus.md#link-a-switch-as-an-actuator).

### Last state reads "Device error"

The device caught an error and carried on. FLEX+ shows where it happened and what went wrong,
in the device's own words. The manual of the device says what its texts mean; for a Shelly
see [its manual](../devices/shelly/pro-3em/README.md#when-something-is-wrong).

### Status turns Silent now and then

FLEX+ counts a device as online while a message arrived within two reporting intervals. A
device that misses reports loses no energy, because the counters in the next report include
it, but it does lose detail. Look at the device's network first: a weak Wi-Fi signal in a meter
cupboard is the usual cause.
