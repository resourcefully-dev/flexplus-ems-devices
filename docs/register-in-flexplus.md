# Register a device in FLEX+

Registering tells FLEX+ that a device exists, which asset it measures and how often it reports.
For a device that speaks the FLEX+ MQTT profile, the same step issues the device's identity:
the certificate it connects with. You do all of it in the FLEX+ app.

Until a device is registered, FLEX+ drops everything it sends. Nothing is kept for later.

## Who can do this

- Adding a sensor takes edit rights in the project.
- The sensor kinds **FLEX+ MQTT device** and **FLEX+ MQTT battery** are only offered to an
  owner of the workspace. If you do not see them in the list, ask an owner to register the
  device.

## 1. Create the hub

A hub is a shared grid connection, or a group of connections under one agreement, that you
measure.

1. Open the project and choose **Hubs**.
2. Choose **New hub**. Give it a name, a kind (**Shared connection** or **Group transport
   agreement**) and a time zone. The contracted import and export, the maximum power and the
   warning percentage are what FLEX+ raises its capacity alarms against.
3. Choose **Create hub**.

## 2. Add the asset

An asset is the thing the device measures: a building, an EV charger, a heat pump, a battery or
a production asset such as solar panels.

1. Open the hub and choose **Add asset**.
2. Pick the kind of asset and choose **Continue**.
3. Name it, choose where it sits (**Directly under the hub**, or under another asset) and fill
   in its connection limit if it has one.
4. Choose **Add asset**. FLEX+ offers to add its sensor right away; you can also do it later
   from the asset.

A battery must go on an asset of the kind **Battery**. The battery sensor kind is not offered
on any other asset.

## 3. Add the sensor

An asset has one sensor at a time. On the asset, under **Sensors**, choose **Add sensor**.

| Field | What to enter |
|---|---|
| **Sensor kind** | **FLEX+ MQTT device** for a meter, with or without a switch. **FLEX+ MQTT battery** for a battery or another storage device |
| **Device id** | The device's own id, typically what its sticker prints. It becomes the device's MQTT client id and the first part of every topic it uses, so it has to match what the device is set to. 1 to 128 characters from `A-Z a-z 0-9 : _ -`. It may not start with `ems-api-` or `flexplus-prod-ems-operator-`, which FLEX+ uses itself |
| **Display name** | The name people see in FLEX+ |
| **Reporting interval** | How often the device reports. Five minutes unless you need another. Intervals shorter than five minutes are reserved for FLEX+'s platform administrators |
| **Alarm when silent for (min)** | An alarm fires when the device sends nothing for this long. It has to be longer than the reporting interval, and starts at three reports |
| **Maximum setpoint (kW)** | Battery only. The largest charge or discharge FLEX+ may ask of the battery, either way. The battery still checks every setpoint against its own maximum |
| **Device key** | How the device gets its private key; see below |

The kind **Shelly EM** in the same list is for a Shelly meter that the FLEX+ team prepared and
sent to you. It issues no certificate. For a meter you set up yourself, a Shelly you installed
the FLEX+ scripts on included, use **FLEX+ MQTT device**. FLEX+ does not read back a meter's
own history to fill gaps for that kind.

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

Choose **Add sensor**. FLEX+ registers the device and issues its identity in one step.

## 4. Download the bundle

The dialog now shows **Identity of** your device: its device id, the broker **Endpoint**, the
**Certificate id** and its three topics. Below them are the files to download:

| File | What it is |
|---|---|
| `certificate.pem` | The device's certificate |
| `AmazonRootCA1.pem` | Amazon Root CA 1, which the device uses to check the broker |
| `thing.json` | The device id (`thing_name`), the `environment`, the broker `endpoint`, the `certificate_id` and the device's `topics` |
| `private-key.pem` | Only when you chose **Generate a key**. With a CSR, the key is the one you made yourself |

Download every file before you close the dialog. With a generated key the dialog says
"Download private-key.pem now: the key is not shown again", and it means it: a click outside
the dialog does not close it, but once you choose **Close** nobody can show that key again.

[Connect to FLEX+](connect-to-flexplus.md) says what the device does with these files.

## Keep the key safe

Whoever holds a device's private key can connect as that device. FLEX+ keeps no private key and
sends no credentials by email.

1. Put one identity on one device. Never install it on a second device.
2. Install the key on the device and keep it off shared drives, repositories, tickets and chat.
3. Once the device holds a generated key, delete every other copy.
4. When a key is lost or may have leaked, revoke the identity (below) and register the device
   again.

FLEX+ cannot send a key a second time. With a CSR it never had the key, and a generated key
passed through once.

## Register on the day you install

- Registering starts the silence alarm at once. A device registered weeks before it is
  installed alarms all that time.
- A device registered late loses what it sent before: FLEX+ drops those messages.
- When you register a device, FLEX+ sends it its reporting interval as a `config` command, and
  tries three times, a minute apart. A device that connects later does not miss out: a device
  that starts without an interval says so, its **Last state** in FLEX+ reads "No reporting
  interval set", and FLEX+ answers with the interval you registered.

## Send the interval again

FLEX+ sends the interval by itself when you register the device, when you change it in the
device's settings, and when the device says it holds none. For anything else, such as a device
that holds another interval than the one FLEX+ shows, open the device's settings on the asset
and choose **Send interval again**. FLEX+ refuses while an earlier send has no answer yet;
wait a few minutes and try again.

While FLEX+ waits for the device to confirm an interval, the settings show "Awaiting
confirmation".

## Link a switch as an actuator

The sensor is enough for readings. To let FLEX+ switch a device's relay, link it as an actuator
as well, after the sensor exists. On the asset, under **Actuators**, choose **Add actuator**.

| Field | What to enter |
|---|---|
| **Device id** | The same id as the sensor. FLEX+ says the device is already registered and links it as it is |
| **What it cuts** | The circuit the switch cuts and what is on it. FLEX+ shows it when someone asks for a reduction |
| **Rated power (kW)** | The power of what the switch cuts |
| **Direction** | **Reduce** when switching the relay on lowers the asset's power, **Increase** when it raises it |
| **Constraints** | The longest reduction, the shortest gap between reductions, the most reduced minutes a day and the heartbeat timeout. FLEX+ sends them to the device, which enforces them within limits of its own. Only the workspace's owners can change them |
| **Switch id** | `0` for a device with one switch. For a Shelly Pro 3EM with the Switch add-on it is `100` |

Always add the sensor first. Typing a new device id straight into the actuator dialog registers
a device of another kind, without an identity.

Until it is linked, a meter holds no constraints and refuses every command to its switch. Its
**Last state** then reads "No constraints on device", which is right for a meter nobody steers.

A battery has no switch and is never linked as an actuator.

## When issuing fails

When FLEX+ registers the device but cannot issue its identity, the device stays registered
without a certificate and the error says so. Fix the cause, then issue the identity from the
device's row under **Sensors**. When the cause is the device id itself (it is refused, or it
already has a certificate from an earlier registration), issuing again fails the same way:
remove the device from the asset and register it under another id.

## Revoke an identity

On the device's row under **Sensors**, choose to revoke its identity. FLEX+ deactivates the
certificate, so the device can no longer connect, and retires the device. Its readings stay.

- A revoke is refused while the device's switch is reduced or a command to it is unanswered:
  release it first. For a battery, stop its setpoint first.
- A replacement is a new device under a new device id. The old id cannot get a new certificate.
