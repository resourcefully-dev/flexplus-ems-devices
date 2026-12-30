# Register a device in FLEX+

A device comes into FLEX+ in two steps, and you do both in the FLEX+ app:

1. **Registering** tells FLEX+ that the device exists and how often it reports. For a device
   that speaks the FLEX+ MQTT profile, the same step issues the device's identity: the
   certificate it connects with. You do it on the project's **Devices** page, with **Add
   device**.
2. **Linking** tells FLEX+ what the device measures. You do it on an asset, with **Add sensor**,
   and it is where the alarm for a silent device is set.

Until a device is registered, FLEX+ drops everything it sends. Nothing is kept for later. A
device that is registered and not linked is kept: its readings are stored, and its row on the
Devices page reads "Not linked".

## Who can do this

- Linking a device to an asset takes edit rights in the project.
- The device kinds **FLEX+ MQTT device** and **FLEX+ MQTT battery** are only offered to an
  owner of the workspace and to FLEX+'s platform administrators. If you do not see them in the
  list, ask an owner to register the device.

## 1. Add the device

Open the project, choose **Devices**, then **Add device**.

| Field | What to enter |
|---|---|
| **Device kind** | **FLEX+ MQTT device** for a meter, with or without a switch, with or without channels. **FLEX+ MQTT battery** for a battery or another storage device |
| **Device id** | The device's own id, typically what its sticker prints. It becomes the device's MQTT client id and the first part of every topic it uses, so it has to match what the device is set to. 1 to 128 characters from `A-Z a-z 0-9 : _ -`. FLEX+ refuses a few names it uses itself, and says so when you save |
| **Display name** | The name people see in FLEX+ |
| **Reporting interval** | How often the device reports. Five minutes unless you need another. Intervals shorter than five minutes are reserved for FLEX+'s platform administrators |
| **Device key** | How the device gets its private key; see below |

The kind **Shelly EM** in the same list is for a Shelly meter that the FLEX+ team prepared and
sent to you. It issues no certificate. For a meter you set up yourself, a Shelly you installed
the FLEX+ scripts on included, use **FLEX+ MQTT device**: it is also the only kind FLEX+ takes
channels from. FLEX+ does not read back a meter's own history to fill gaps for that kind.

There is nothing to fill in about an asset here: a device is added to the project, and linked
later.

### Choose how the device gets its key

**Certificate signing request (recommended).** You make the private key yourself, on the device
or on the computer that sets it up, and send FLEX+ only a certificate signing request (CSR).
The key never leaves the place it was made. Paste the CSR into the dialog or choose its `.csr`
or `.pem` file. FLEX+ accepts one PEM `CERTIFICATE REQUEST` over an RSA key of at least 2048
bits, or an EC key on P-256 or P-384.

With OpenSSL, on the computer that sets the device up:

```sh
openssl req -new -newkey rsa:2048 -nodes -keyout private-key.pem -out device.csr -subj "/CN=<device id>"
```

or, for an EC key:

```sh
openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -keyout private-key.pem -out device.csr -subj "/CN=<device id>"
```

`private-key.pem` stays with you and goes onto the device. `device.csr` goes into the dialog.

**Generate a key.** For firmware that has its credentials compiled in and cannot make a CSR,
FLEX+ has a key generated together with the certificate. The dialog offers it for download
once. FLEX+ keeps no copy.

Choose **Add device**. FLEX+ registers the device and issues its identity in one step.

## 2. Download the bundle

The dialog now shows **Identity of** your device: its device id, the broker **Endpoint**, the
**Certificate id** and its four topics, for telemetry, state, commands and info. Below them are
the files to download, one by one or all at once with **Download all as ZIP**:

| File | What it is |
|---|---|
| `certificate.pem` | The device's certificate |
| `AmazonRootCA1.pem` | Amazon Root CA 1, which the device uses to check the broker |
| `thing.json` | The device id (`thing_name`), the `environment`, the broker `endpoint`, the `certificate_id` and the device's `topics`: `telemetry`, `state`, `command` and `info` |
| `private-key.pem` | Only when you chose **Generate a key**. With a CSR, the key is the one you made yourself, and the ZIP holds none |

Download every file before you close the dialog. With a generated key the dialog says
"Download private-key.pem now, on its own or in the ZIP: the key is not shown again", and it
means it: a click outside the dialog does not close it, but once you choose **Close** nobody can
show that key again. If that happens, [issue a new identity](#a-new-identity-for-the-same-device).

[Connect to FLEX+](connect-to-flexplus.md) says what the device does with these files.

## 3. Link the device to its asset

### The hub and the asset

A hub is a shared grid connection, or a group of connections under one agreement, that you
measure. An asset is the thing a device measures: a building, an EV charger, a heat pump, a
battery or a production asset such as solar panels. If they exist already, go on to the link.

1. Open the project and choose **Hubs**, then **New hub**. Give the hub a name, a kind (**Shared
   connection** or **Group transport agreement**) and a time zone. The contracted import and
   export, the maximum power and the warning percentage are what FLEX+ raises its capacity
   alarms against. Choose **Create hub**.
2. Open the hub and choose **Add asset**. Pick the kind of asset and choose **Continue**. Name
   it, choose where it sits (**Directly under the hub**, or under another asset) and fill in its
   connection limit if it has one. Choose **Add asset**.

A battery must go on an asset of the kind **Battery**. A battery is not offered on any other
asset.

### The link

An asset has one sensor at a time. On the asset, under **Sensors**, choose **Add sensor**, and
the sensor kind **Device of this project**.

| Field | What to enter |
|---|---|
| The device | A device of this project, or one channel of a device with channels. FLEX+ lists the ones that can still be linked here |
| **Alarm when silent for (min)** | An alarm fires when the device sends nothing for this long. It has to be longer than the reporting interval, and starts at three reports |
| **Maximum setpoint (kW)** | Battery only. The largest charge or discharge FLEX+ may ask of the battery, either way. The battery still checks every setpoint against its own maximum |

A meter, or a channel, can be linked once in a hub, and in several hubs. A battery has one link
at a time, and only to a battery asset.

**The alarm starts with the link.** A device that is registered and not yet linked raises no
alarm, however long it is silent.

### Link a board's channels

A meter that measures several circuits reports each one as a
[channel](../spec/common-rules.md#channels), and each channel is linked to the asset whose
circuit it measures. FLEX+ learns a device's channels, and their names, from the
[info message](../spec/common-rules.md#the-info-message) the device sends.

1. Register the device as above, and [connect it](connect-to-flexplus.md).
2. Wait until its channels show: on the **Devices** page, open the device. Under **Channels**
   it lists each channel by the name the device gave it. They appear once the device has
   connected and answered its reporting interval, which is when it sends its info message.
3. Link each channel: choose **Link to an asset** next to it, or open the asset, choose **Add
   sensor** and pick the channel.

Until FLEX+ has received the device's info message, **Add sensor** offers the device whole,
without channels. Do not link it that way: a device with channels sends no total, so an asset
linked to the whole device shows nothing. Wait for the channels.

When a channel's name changes on the device, FLEX+ shows the new name once the device has sent
it. A channel that the device no longer declares keeps its readings, and reports no new ones.

## Keep the key safe

Whoever holds a device's private key can connect as that device. FLEX+ keeps no private key and
sends no credentials by email.

1. Put one identity on one device. Never install it on a second device.
2. Install the key on the device and keep it off shared drives, repositories, tickets and chat.
3. Once the device holds a generated key, delete every other copy.
4. When a key is lost or may have leaked,
   [revoke the identity and issue a new one](#a-new-identity-for-the-same-device). The device
   keeps its device id.

FLEX+ cannot send a key a second time. With a CSR it never had the key, and a generated key
passed through once.

## When to register and when to link

- **Register before the device connects.** A device that sends before it is registered loses
  what it sent: FLEX+ drops those messages, its info message included.
- **Link on the day you install.** The silence alarm starts with the link, so an asset linked
  weeks before its device is installed alarms all that time. Registering early costs nothing.
- When you register a device, FLEX+ sends it its reporting interval as a `config` command, and
  tries three times, a minute apart. A device that connects later does not miss out: a device
  that starts without an interval says so, its **Last state** in FLEX+ reads "No reporting
  interval set", and FLEX+ answers with the interval you registered.

## The device's page

On the **Devices** page, open a device to see what FLEX+ knows of it: its **Status**, **Last
seen** and **Last state**, its readings, the **Live** view, its channels, its reporting interval
and its identity. Everything below that is not about one asset is done here.

### Send the interval again

FLEX+ sends the interval by itself when you register the device, when you change it on the
device's page, and when the device says it holds none. For anything else, such as a device that
holds another interval than the one FLEX+ shows, open the device's page and choose **Send
interval again**. FLEX+ refuses while an earlier send has no answer yet; wait a few minutes and
try again.

While FLEX+ waits for the device to confirm an interval, the page shows "Awaiting
confirmation".

A device with channels sends its info message right after it answers, so **Send interval again**
is also the way to make it tell FLEX+ its channels again.

### Change the interval

The interval is the device's, and is changed on the device's page. The silence minutes belong
to a link, and are changed on the asset. The interval has to stay shorter than the silence
minutes of every asset the device, or any of its channels, is linked to: FLEX+ refuses a longer
one, because the device would count as silent between two of its reports. To raise the
interval past that, raise **Alarm when silent for (min)** on the asset first.

## Link a switch as an actuator

The sensor link is enough for readings. To let FLEX+ switch a device's relay, link it as an
actuator as well, after the device is registered. On the asset, under **Actuators**, choose
**Add actuator**.

| Field | What to enter |
|---|---|
| **Device id** | The id of the registered device. FLEX+ says the device is already registered and links it as it is |
| **What it cuts** | The circuit the switch cuts and what is on it. FLEX+ shows it when someone asks for a reduction |
| **Rated power (kW)** | The power of what the switch cuts |
| **Direction** | **Reduce** when switching the relay on lowers the asset's power, **Increase** when it raises it |
| **Constraints** | The longest reduction, the shortest gap between reductions, the most reduced minutes a day and the heartbeat timeout. FLEX+ sends them to the device, which enforces them within limits of its own. Only the workspace's owners can change them |
| **Switch id** | `0` for a device with one switch. For a Shelly Pro 3EM with the Switch add-on it is `100`. For a Shelly with several switches, the id of the one FLEX+ should steer |

Always register the device first, on the Devices page. Typing a new device id straight into the
actuator dialog registers a device of another kind, without an identity.

Until it is linked as an actuator, a meter holds no constraints and refuses every command to its
switch. Its **Last state** then reads "No constraints on device", which is right for a meter
nobody steers.

The switch belongs to the device, not to one of its channels: a board with channels and a relay
is linked as an actuator under its own device id.

A battery has no switch and is never linked as an actuator.

## When issuing fails

When FLEX+ registers the device but cannot issue its identity, the device stays registered
without a certificate and the error says so. Fix the cause, then choose **Issue identity** on
the device's page.

FLEX+ refuses a device id outright in two cases: the id belongs to another FLEX+ environment,
or it still has an active certificate that FLEX+ does not know as this device's. Issuing again
then fails the same way. Archive the device (below) and register it under another id.

## A new identity for the same device

A device keeps its device id for life. When its key is lost, when the bundle may have leaked, or
when you closed the dialog before downloading a generated key:

1. On the device's page, choose **Revoke identity**, if the device still has an active
   certificate.
2. On the same page, choose **Issue identity**. Choose the device key as when you registered:
   a CSR, the same one or one for a new key, or a generated key.
3. Download the new bundle and put it on the device. Only the certificate, the
   `certificate_id` and, when you made a new one, the key differ: the device id, the endpoint
   and the topics are the same.

The device, its readings, its channels and its links stay as they are.

## Revoke an identity

On the device's page, choose **Revoke identity**. FLEX+ deactivates the certificate, so the
device can no longer connect. Nothing else changes: the device stays registered, and keeps its
readings, its links and its silence alarm, which fires when the device stays cut off for long
enough. A board's channels share its certificate, so they are cut off with it.

- A revoke is refused while the device's switch is reduced or a command to it is unanswered:
  release it first. For a battery, stop its setpoint first.
- To let the device connect again, [issue a new identity](#a-new-identity-for-the-same-device)
  for it. The device id stays the same.

## Archive and delete a device

**Archive** a device that leaves the project for good. On the device's page, choose **Archive
device**.

- A device with a certificate is archived in two steps: **Revoke identity** first, then
  **Archive device**. FLEX+ refuses to archive a device whose certificate is still active.
- Archiving cannot be undone. The device's links to its assets end, and a board takes its
  channels with it. Its readings stay, and the assets keep their history.
- The device id is free again: it can be registered anew, as a new device without the old
  one's readings.
- It is refused while the device's switch is reduced or waits for an answer, or its battery
  holds a setpoint.

An archived device is read-only. The Devices page shows it when you choose to see archived
devices, and its page still opens.

**Delete permanently** goes further, and is only offered for an archived device. It deletes the
device with its readings, its links, its alarms and its instructions, and the assets and hubs
it measured lose its share of their history. The dialog says which readings and which assets
that is before you confirm. It cannot be undone.
