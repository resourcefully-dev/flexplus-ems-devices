# Connect a device to FLEX+

This page lists the settings a device needs to reach FLEX+'s MQTT broker. You need the bundle
from [Register in FLEX+](register-in-flexplus.md): `certificate.pem`, `private-key.pem`,
`AmazonRootCA1.pem` and `thing.json`.

The rules behind every setting are in the profile, under
[Identity and connection](../spec/common-rules.md#identity-and-connection).

## Production only

FLEX+ has one environment for outside devices: production. There is no test or staging broker
to try a device against, and `environment` in `thing.json` says `prod`. A device that connects
with its bundle is live: its readings are stored and count toward its hub.

So check the device on your own computer first, with
[Check your device](check-your-device.md), and connect it to FLEX+ once it behaves.

## The connection

| Setting | Value |
|---|---|
| Protocol | MQTT 3.1.1 over TLS |
| Host | `endpoint` from `thing.json`. It looks like `<id>-ats.iot.<region>.amazonaws.com`: the broker is AWS IoT Core |
| Port | 8883 |
| Server name (SNI) | The same host. The TLS handshake has to send it |
| Server certificate | Checked against `AmazonRootCA1.pem` |
| Client certificate | `certificate.pem`, with `private-key.pem` as its key (mutual TLS) |
| Client id | `thing_name` from `thing.json`, exactly. The broker refuses any other client id for this certificate |
| Username and password | None |
| Last Will | None |

The device connects out; nothing connects in to it. The site's network has to let it reach the
endpoint on port 8883. A network that blocks outgoing traffic on that port keeps the device
offline.

The device also needs the time. It sets its clock from a time source such as NTP and sends no
readings until it has; see [Check it works](check-it-works.md#the-clock-is-not-set).

One identity is one device. Two devices on the same identity share a client id, the broker
keeps one connection per client id, and each connection throws the other out.

## The topics

`<thing>` is the device id you registered, `thing_name` in `thing.json`. The same file lists
four of them under `topics`: `telemetry`, `state`, `command` and `info`.

| Topic | Direction | QoS | Retained | Content |
|---|---|---|---|---|
| `<thing>/ems/telemetry` | Device to FLEX+ | 1 | No | [Telemetry](../spec/common-rules.md#telemetry): one report per reporting interval |
| `<thing>/ems/state` | Device to FLEX+ | 1 | Yes | [State messages](../spec/common-rules.md#state-messages): on every change and as the answer to a command |
| `<thing>/ems/live` | Device to FLEX+ | 0 | No | [Live view](../spec/common-rules.md#live-view): every 2 seconds, only while someone watches |
| `<thing>/ems/info` | Device to FLEX+ | 1 | No | [The info message](../spec/common-rules.md#the-info-message): what the device is and, for a meter with channels, the name of each channel. Optional for a device without channels |
| `<thing>/ems/cmd` | FLEX+ to device | 1 | No | [Commands](../spec/common-rules.md#commands): the device subscribes at QoS 1 |

Every message the device sends is one JSON object that carries `"v": 1`.

## What the broker allows

The broker enforces these, and it is strict: it does not answer with an error, it closes the
connection.

| The device | Allowed | Otherwise |
|---|---|---|
| Publishes | On topics under `<thing>/` only, and never on `<thing>/ems/cmd` | The broker disconnects the device |
| Publishes with the retain flag | On `<thing>/ems/state` only. So never on `<thing>/ems/info` | The broker disconnects the device |
| Subscribes | To `<thing>/ems/cmd`, written out in full, with no wildcard | The broker refuses the subscription |

A device that connects and drops again every few seconds is usually breaking one of these
three.

## After every reconnect

When the device loses its connection it reconnects on its own. Once it is back it:

1. subscribes to `<thing>/ems/cmd` again;
2. publishes its last state again, retained;
3. publishes its info message again, if it sends one, after that state.

Without the second, FLEX+ never learns of a release the device made while it was offline.
Without the third, a meter with channels may be left with channels FLEX+ does not know: FLEX+
keeps only the newest info message it received while the device was registered.

## A new certificate

When FLEX+ issues a new identity for a device, because its key was lost or its old identity was
revoked, the device id, the endpoint and the topics stay the same. Only `certificate.pem`, the
`certificate_id` in `thing.json` and, if a new key was made, `private-key.pem` change. Replace
those on the device and reconnect. See
[A new identity for the same device](register-in-flexplus.md#a-new-identity-for-the-same-device).

## Try the bundle from a computer

Before the bundle goes onto the device, you can check that it connects, with the Mosquitto
clients on the computer that holds the files:

```sh
mosquitto_sub -h <endpoint> -p 8883 --cafile AmazonRootCA1.pem --cert certificate.pem --key private-key.pem -i <thing> -t '<thing>/ems/cmd' -q 1 -d
```

`-d` prints the handshake. `CONNACK (0)` followed by `SUBACK` means the endpoint, the
certificate, the key and the client id are right. Stop it with Ctrl-C before the device
connects: the two would share the client id.

## Next

[Check it works](check-it-works.md) in the FLEX+ app.
