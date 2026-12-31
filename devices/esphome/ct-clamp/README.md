# ESP32 CT clamp sensor (ESPHome) on FLEX+

How to take an ESP32 board with CT clamps from your desk to a meter that reports
to FLEX+. The board runs [ESPHome](https://esphome.io/), and this folder holds its
configuration: ESPHome reads the clamps, and a small C++ file speaks the
[FLEX+ MQTT profile](../../../spec/README.md), version 1, to FLEX+'s broker with the board's own
certificate.

**The quick route is the [setup wizard](../../../wizard/README.md)**, a page in your browser that does
steps 2 to 6 below with you. This manual is the route by hand, and explains what the wizard does.

To FLEX+ the board is a **meter**: it reports energy and power, serves the live view, and says
what it is in an info message. Its clamps are either the phases of one connection, or a circuit
each, which FLEX+ shows as separate [channels](../../../spec/common-rules.md#channels). With a
relay on one of its pins it is a **meter with one switch**, which FLEX+ may use to take a load
off for a while. The relay is optional. Without one, the board refuses commands to a switch it
does not have.

You test it in two stages, so a mistake shows up where it is cheap:

1. **Against a broker on your own computer**, without TLS or a certificate. You see every
   message the board sends and play FLEX+'s part by hand.
2. **Against FLEX+**, with the certificate FLEX+ issues, once the board behaves.

## What is in this folder

| File | What it does |
|---|---|
| [`flexplus-ct.yaml`](flexplus-ct.yaml) | Your board: its device id, and a list of the parts below it uses. The only YAML you edit; the lines to change are marked `EDIT` and `OPTIONAL` |
| [`flexplus_profile.h`](flexplus_profile.h) | The profile: reports on a fixed clock, in phases or in channels, the live view, the info message, the answers to every command, the relay's rules, updates, what is kept across a restart |
| [`flexplus_update.h`](flexplus_update.h) | The way back to the firmware the board ran before an update |
| [`packages/board.yaml`](packages/board.yaml) | The ESP32 itself: its names, its log, its Wi-Fi network and its hotspot |
| [`packages/flexplus-profile.yaml`](packages/flexplus-profile.yaml) | Wires the profile to the clock, the MQTT client and a once-a-second schedule |
| [`packages/ct-clamp.yaml`](packages/ct-clamp.yaml) | One clamp: the ADC pin, the current, its calibration, and its channel's key and name |
| [`packages/connect-local.yaml`](packages/connect-local.yaml) | The broker on your computer: plain MQTT, port 1883 |
| [`packages/connect-flexplus.yaml`](packages/connect-flexplus.yaml) | FLEX+'s broker: MQTT over TLS, port 8883, with the board's certificate |
| [`packages/remote-update.yaml`](packages/remote-update.yaml) | New firmware over the internet, fetched by the board when FLEX+ sends the `update` command |
| [`packages/switch.yaml`](packages/switch.yaml) | Optional: a relay that FLEX+ may switch |
| [`packages/wifi-second.yaml`](packages/wifi-second.yaml) | Optional: a second Wi-Fi network |
| [`packages/api.yaml`](packages/api.yaml) | Optional: Home Assistant, and the board's log over Wi-Fi |
| [`packages/ota.yaml`](packages/ota.yaml) | Optional: new firmware over Wi-Fi, from a computer on the board's own network |
| [`secrets.example.yaml`](secrets.example.yaml) | The layout of `secrets.yaml`, which holds the passwords and, later, the key |
| [`find-device-id.py`](find-device-id.py) | Shows the board plugged in over USB and suggests a unique device id, from its MAC address |
| [`bundle-to-secrets.py`](bundle-to-secrets.py) | Writes the bundle FLEX+ issues into `secrets.yaml` |
| [`test/`](test/run.sh) | Runs `flexplus_profile.h` on your computer and checks every message it sends against the profile, without a board. `test/run.sh`, after one build of the board |

## What you need

- An ESP32 development board (the configuration is for `esp32dev`, the common ESP32-WROOM
  boards) and a USB cable.
- One to six CT clamps with a voltage output circuit: an SCT-013 with its burden resistor and
  a mid-point bias, or a ready-made clamp board, each on one of the ESP32's ADC1 pins.
- For switching: a relay board whose input works on the ESP32's 3.3 V, and a contactor for the
  circuit it switches.
- A computer with Python 3, [ESPHome](https://esphome.io/guides/installing_esphome/) 2026.3 or
  later (`pip install esphome`), the [Mosquitto](https://mosquitto.org/) broker and clients, and
  `openssl`. On a Mac: `brew install esphome mosquitto`. Some boards also need the USB-to-serial
  driver for their chip (CP210x or CH340).
- A Wi-Fi network for the board that lets it connect out on port 8883 and reach a time server.
- An owner of the FLEX+ workspace, to register the board.

The steps, in the order to do them:

1. [Wire the clamps](#1-wire-the-clamps), and the relay if there is one
2. [Prepare the folder](#2-prepare-the-folder)
3. [Test it against a broker on your computer](#3-test-it-against-a-broker-on-your-computer)
4. [Register the board in FLEX+](#4-register-the-board-in-flex)
5. [Try the bundle from your computer](#5-try-the-bundle-from-your-computer)
6. [Connect the board to FLEX+](#6-connect-the-board-to-flex)
7. [Check it in FLEX+](#7-check-it-in-flex)

## 1. Wire the clamps

Have a qualified electrician fit clamps inside a distribution board. A clamp goes around **one**
conductor, the phase or the neutral, never the whole cable: around both the currents cancel and
it reads nothing.

Each clamp's circuit goes to one ADC1 pin: GPIO32, 33, 34, 35, 36 or 39. Do not use ADC2 pins
(GPIO0, 2, 4, 12 to 15, 25 to 27): they stop working once Wi-Fi is on. The configuration uses
GPIO39 for the first clamp, then GPIO34 and GPIO35.

**How many clamps, and what they are on.** The board reports in one of two forms, which you
choose with `report_form` in step 2:

| What you measure | `report_form` | Clamps | FLEX+ shows |
|---|---|---|---|
| A single-phase connection or one circuit | `phases` | One, `clamp: "1"` | One meter: the total, and L1 equal to it |
| A three-phase connection | `phases` | One per phase, `clamp: "1"`, `"2"` and `"3"` | One meter: each phase, and their sum as the total |
| Circuits that have nothing to do with each other | `channels` | One per circuit, up to six | A channel per clamp, each with its own name, readings and link to an asset |

With `channels` the board sends no total: FLEX+ adds nothing up, and each channel is linked to
the asset whose circuit it measures. The six are the ESP32's free ADC1 pins; the profile itself
allows a device 16 channels.

**A channel's key.** Each channel has a key, `key` in step 2, which is part of every message:
1 to 8 lower-case letters and digits, starting with a letter, and never `l1`, `l2` or `l3`. `c1`,
`c2` and so on do. A key belongs to one circuit for as long as the board lives. Changing a
channel's `name` is a rename, and FLEX+ follows it. When you move a clamp to **another**
circuit, give it a key the board never used: FLEX+ then starts a new channel for it, and the
old one keeps its readings. A key that is used again for another circuit would put two
circuits' readings into one history.

### Wire the relay

Skip this without a relay. Have a qualified electrician do the mains side. The relay on the
board switches the coil of a contactor, and the contactor switches the circuit.

- **The relay is off in normal operation.** The relay switched on is what FLEX+ calls "reduced".
  It is off at every start, and every safeguard ends with the relay off. So wire the contactor in
  such a way that the load runs normally while the relay is off, and that switching the relay on
  cuts the circuit (or, for a load FLEX+ should switch on rather than off, starts it). A board
  that loses power then leaves the load as it normally is.
- **The pin.** Use GPIO16 to 19, 21 to 23, 25 to 27, 32 or 33, and not one a clamp is on. GPIO34 to
  39 can only read. GPIO0, 2, 5, 12 and 15 decide how the chip starts, GPIO6 to 11 belong to its
  flash, GPIO1 and 3 to the USB port, and GPIO14 moves while it starts: a relay on one of those
  can click at a start or keep the board from starting.
- **Active low.** Many relay boards switch on when their input is **low**. For such a board, set
  `relay_inverted` to `"true"` in step 2. Check it before the contactor is connected: after a
  start the relay has to be off.

## 2. Prepare the folder

1. Copy the folder `devices/esphome/ct-clamp` of this repository, the one this manual is in, to a
   place of your own outside the repository. The key will end up in the copy, and it does not
   belong in a repository. Without a copy of the repository yet, get one first:

    ```sh
    git clone https://github.com/resourcefully-dev/flexplus-ems-devices.git
    ```

    Then, from the folder that holds `flexplus-ems-devices`:

    ```sh
    mkdir -p ~/esphome
    cp -R flexplus-ems-devices/devices/esphome/ct-clamp ~/esphome/flexplus-ct
    cd ~/esphome/flexplus-ct
    ```

    From here on you work in `~/esphome/flexplus-ct`: every file you edit and every `esphome`
    command below is in that copy.

2. Choose the board's **device id**, `thing_name` in `flexplus-ct.yaml`: the name FLEX+ will know
   it by, the MQTT client id and the first part of every topic. **It can be any name you like**,
   of up to 31 lowercase letters, digits and hyphens, as long as no other device has it. FLEX+
   itself allows longer ids and more characters, but ESPHome does not: the id is also the board's
   name on your network (`<device id>.local`), the name of its hotspot and, as
   `FLEX+ <device id>`, its name in Home Assistant if you add it there.

    We recommend the id this script suggests, because it is different for every board. Plug the
    board in over USB and run:

    ```sh
    python3 find-device-id.py
    ```

    It shows what board you have, checks that its chip is the one `flexplus-ct.yaml` is made for,
    and suggests an id that ends in the last six characters of the board's MAC address:

    ```
    Your board

      🔌 Port         /dev/cu.usbserial-0001
      🧠 Chip         ESP32-D0WD (revision v1.0)
      📡 Features     Wi-Fi, BT, Dual Core + LP Core, 240MHz, Vref calibration in
                      eFuse, Coding Scheme None
      💎 Crystal      40MHz
      📇 MAC address  24:6f:28:a1:b2:c3
      🆔 Device id    esp32-ct-a1b2c3

    ✅ This chip is the one flexplus-ct.yaml is made for.
    ```

    Set that id, or your own, in `flexplus-ct.yaml`:

    ```yaml
    substitutions:
      thing_name: esp32-ct-a1b2c3
    ```

    Use the same id from the first test on: the topics on your computer are then the topics
    FLEX+ will see. In step 4 you register the board in FLEX+ under exactly this id.

    When the script cannot read the board, check that the computer sees it. `ls /dev/cu.*` on a
    Mac, or `ls /dev/ttyUSB* /dev/ttyACM*` on Linux, has to list at least one more port with the
    board plugged in than without it. If it does not, try another USB cable, as some only charge,
    and then the driver for the board's USB chip (see [What you need](#what-you-need)). With more
    than one board plugged in, give the port: `python3 find-device-id.py /dev/cu.usbserial-0001`.

3. Set `mains_voltage` (230 in most of Europe) and `report_form`, `phases` or `channels`, and
   list your clamps under `packages`: one `clamp_` entry per clamp, with its number `clamp` and
   its `adc_pin`. Uncomment the entries for a second and a third clamp, and copy one for each
   further clamp, with the next number and another ADC1 pin.

    With `channels`, give every clamp the two lines marked `CHANNELS`: its `key` and its `name`,
    which is what FLEX+ calls the channel, 1 to 32 characters. In a name, write a `"` as `\"`,
    a `\` as `\\`, and do not use `$`.

    ```yaml
      clamp_1: !include
        file: packages/ct-clamp.yaml
        vars:
          clamp: "1"
          adc_pin: GPIO39
          key: c1
          name: "Heat pump"
    ```

    To call a clamp by its circuit in the board's log and in Home Assistant, add its name under
    `vars`, for example `circuit: "Kitchen"`. In the phases form FLEX+ keeps showing L1 to L3.

    With a relay, uncomment the `relay` entry at the end of the file too, and set its `relay_pin`
    and `relay_inverted`.

4. Copy `secrets.example.yaml` to `secrets.yaml` and fill it in:

    | Entry | What to put | Needed |
    |---|---|---|
    | `wifi_ssid`, `wifi_password` | The Wi-Fi network the board joins | Yes |
    | `ap_password` | A password of your own, at least 8 characters, for the hotspot the board opens when it cannot reach its Wi-Fi | Yes |
    | `local_broker` | The address of the computer you test from (`ipconfig getifaddr en0` on a Mac) | For step 3 |
    | `api_encryption_key` | A key from `openssl rand -base64 32` | With the `api` line: for Home Assistant, and the board's log over Wi-Fi |
    | `ota_password` | A password of your own | With the `ota` line: for new firmware over Wi-Fi |
    | `wifi2_ssid`, `wifi2_password` | A second network the board may join | With the `wifi_second` line |

    The last three are optional, and FLEX+ uses none of them. Each belongs to one line under
    `packages` in `flexplus-ct.yaml`. Put a `#` in front of that line to do without it, or take
    the `#` away to use it. `api` and `ota` are on to begin with, and `wifi_second` is off. While
    a line is on, ESPHome stops when its entry is missing. Without `ota` you always flash over
    USB, and without `api` you read the log over USB.

5. Check the configuration:

    ```sh
    esphome config flexplus-ct.yaml
    ```

    It ends with `Configuration is valid!`.

## 3. Test it against a broker on your computer

This is [Check your device](../../../docs/check-your-device.md) for this board, with the answers
it gives.

**Start a broker.** Save this as `local-broker.conf`:

```
listener 1883
allow_anonymous true
```

and run it in a terminal of its own:

```sh
mosquitto -c local-broker.conf -v
```

**Watch the board's topics** in a second terminal, with your device id for `<thing>`:

```sh
mosquitto_sub -h localhost -t '<thing>/#' -v
```

**Flash the board.** `flexplus-ct.yaml` uses `connect-local.yaml` to begin with. Plug the board
in over USB and run:

```sh
esphome run flexplus-ct.yaml
```

The first build takes several minutes. Choose the USB port when asked. Once flashed, the same
command keeps showing the board's log. Every message the profile sends or receives is in it,
on a line tagged `flexplus`: `->` and the topic for what it sends, `<- cmd` for a command it
receives.

```
-> esp32-ct-a1b2c3/ems/state {"v":1,"reduced":false,"reason":"no_rules","ts":null}
```

A line with `-x` in place of `->` is a message the board could not send because it was not
connected.

**What you should see,** in the `mosquitto_sub` terminal:

1. **At start**, on `<thing>/ems/state`: `no_rules`, because the board holds no rules for a
   switch, then `no_config`, because it holds no reporting interval yet. `ts` is `null` when the
   board's clock was not set yet at that moment. Then, on `<thing>/ems/info`, the info message:
   what the board is and which firmware it runs.

    ```
    esp32-ct-a1b2c3/ems/state {"v":1,"reduced":false,"reason":"no_rules","ts":null}
    esp32-ct-a1b2c3/ems/state {"v":1,"reduced":false,"reason":"no_config","ts":1796633862}
    esp32-ct-a1b2c3/ems/info {"v":1,"ts":1796633862,"model":"esp32-ct","fw":"2.1.0"}
    ```

    With `channels`, the info message also names every channel under its key:

    ```
    esp32-ct-a1b2c3/ems/info {"v":1,"ts":1796633862,"model":"esp32-ct","fw":"2.1.0","name_c1":"Heat pump","name_c2":"Car charger"}
    ```

    The state messages are retained and the info message is not: FLEX+'s broker lets a device
    retain on its state topic only.

2. **Nothing on any other topic.** ESPHome publishes nothing of its own: no status, no sensor
   states, no logs. At FLEX+ a publish outside `<thing>/` gets the board disconnected.

Then play FLEX+'s part from a third terminal, and compare the answers.

**Give it a reporting interval.** FLEX+ does this when you register the board. Use 60 seconds to
see reports quickly:

```sh
mosquitto_pub -h localhost -q 1 -t '<thing>/ems/cmd' -m '{"type":"config","id":"test-1","report_interval_seconds":60}'
```

```
esp32-ct-a1b2c3/ems/state {"v":1,"reduced":false,"reason":"config","ts":1796633910,"id":"test-1"}
esp32-ct-a1b2c3/ems/info {"v":1,"ts":1796633910,"model":"esp32-ct","fw":"2.1.0"}
```

The info message follows every `config` the board carries out, also when the interval is the one
it held: FLEX+ drops an info that arrives before the board is registered, and registering is
what sends the `config`. A refused `config` (`bad_config`) is not followed by one.

At the next whole minute the first report arrives, with no power yet; from the second on, power
is the average over the minute. In the phases form a board with one clamp sends the `_l1` keys as
well:

```
esp32-ct-a1b2c3/ems/telemetry {"v":1,"ts":1796633940,"energy_import_wh":12.346,"energy_export_wh":0,"power_w":null,"energy_import_wh_l1":12.346,"energy_export_wh_l1":0,"power_w_l1":null}
esp32-ct-a1b2c3/ems/telemetry {"v":1,"ts":1796634000,"energy_import_wh":21.546,"energy_export_wh":0,"power_w":552,"energy_import_wh_l1":21.546,"energy_export_wh_l1":0,"power_w_l1":552}
```

With `channels` a report holds each channel's three keys and nothing else, so no total:

```
esp32-ct-a1b2c3/ems/telemetry {"v":1,"ts":1796634000,"energy_import_wh_c1":21.546,"energy_export_wh_c1":0,"power_w_c1":552,"energy_import_wh_c2":3.2,"energy_export_wh_c2":0,"power_w_c2":96}
```

A channel whose clamp gave no reading for 30 seconds is left out of the report, and comes back
with its counters and, in its first report, no power. When no channel can be read the board
sends no report at all.

Put a load through a clamp, a kettle or a heater, and watch its power follow in the next report.

**Ask for the live view**, as FLEX+ does while someone watches:

```sh
mosquitto_pub -h localhost -q 1 -t '<thing>/ems/cmd' -m '{"type":"watch","seconds":20,"id":"live-test-1"}'
```

No state message. For 20 seconds, every 2 seconds, on `<thing>/ems/live`:

```
esp32-ct-a1b2c3/ems/live {"v":1,"ts":1796634012,"power_w":2047.5,"power_w_l1":2047.5,"current_a_l1":8.9}
```

With `channels`, the same per channel and without a total:

```
esp32-ct-a1b2c3/ems/live {"v":1,"ts":1796634012,"power_w_c1":2047.5,"current_a_c1":8.9,"power_w_c2":96.6,"current_a_c2":0.42}
```

**Commands for a switch, on a board without a relay.** It has no switch, and says so:

```sh
mosquitto_pub -h localhost -q 1 -t '<thing>/ems/cmd' -m '{"type":"rules","id":"test-2","max_reduce_minutes":30,"min_gap_minutes":5,"daily_cap_minutes":240,"heartbeat_timeout_minutes":3,"switch_id":0}'
mosquitto_pub -h localhost -q 1 -t '<thing>/ems/cmd' -m "{\"type\":\"heartbeat\",\"ts\":$(date +%s)}"
mosquitto_pub -h localhost -q 1 -t '<thing>/ems/cmd' -m "{\"type\":\"reduce\",\"id\":\"test-3\",\"until\":$(($(date +%s) + 60))}"
```

```
esp32-ct-a1b2c3/ems/state {"v":1,"reduced":false,"reason":"rules_above_ceiling","ts":1796634030,"id":"test-2","field":"switch_id"}
esp32-ct-a1b2c3/ems/state {"v":1,"reduced":false,"reason":"no_rules","ts":1796634031,"id":"test-3"}
```

and nothing for the heartbeat.

**Commands for a switch, on a board with a relay.** This really switches the relay, so test with
the contactor disconnected or with a load that may go off. Send the same three commands. The
board takes the rules, says nothing to the heartbeat, and switches the relay on:

```
esp32-ct-a1b2c3/ems/state {"v":1,"reduced":false,"reason":"rules","ts":1796634030,"id":"test-2","rules":{"max_reduce_minutes":30,"min_gap_minutes":5,"daily_cap_minutes":240,"heartbeat_timeout_minutes":3,"switch_id":0}}
esp32-ct-a1b2c3/ems/state {"v":1,"reduced":true,"reason":"reduce","ts":1796634031,"id":"test-3"}
```

After the 60 seconds it switches the relay off by itself:

```
esp32-ct-a1b2c3/ems/state {"v":1,"reduced":false,"reason":"until_passed","ts":1796634091}
```

- **A second reduce within five minutes** is refused with `min_gap`: the rules ask for five
  minutes between two reductions.
- **A reduce more than three minutes after the last heartbeat** is refused with `no_heartbeat`.
  Send the heartbeat right before it, as FLEX+ does.
- **Release.** After those five minutes, send the heartbeat and the reduce again, and end it
  yourself. The answer is `release` with `"reduced":false`:

    ```sh
    mosquitto_pub -h localhost -q 1 -t '<thing>/ems/cmd' -m '{"type":"release","id":"test-5"}'
    ```

**Malformed commands** get `bad_command`:

```sh
mosquitto_pub -h localhost -q 1 -t '<thing>/ems/cmd' -m 'not json'
mosquitto_pub -h localhost -q 1 -t '<thing>/ems/cmd' -m '{"type":"config","id":"test-4","report_interval_seconds":61}'
```

The first is answered `bad_command` without an `id`; the second `bad_config` with `test-4`,
because 61 is not one of the allowed intervals, and the board keeps reporting every 60 seconds.

**Restart and reconnect.**

- Press the board's EN (reset) button. It starts with `no_rules` only, or with `boot` only once
  it holds rules for its relay: it kept the interval, and the rules. The info message follows.
  A relay that was on is off. Its counters carry on from where they were, each channel's under
  its own key, and its first report after the start has no power.
- Stop Mosquitto with Ctrl-C and start it again. Within a minute the board reconnects and
  publishes its last state again, and then the info message.

When all of this matches, the board does what FLEX+ expects of it. The
[conformance checklist](../../../spec/conformance-checklist.md) has every rule.

## 4. Register the board in FLEX+

Follow [Register in FLEX+](../../../docs/register-in-flexplus.md): on the project's **Devices**
page choose **Add device**, with these values:

| Field | Value for this board |
|---|---|
| **Device kind** | **FLEX+ MQTT device** |
| **Device id** | `thing_name` from `flexplus-ct.yaml`, exactly |
| **Display name** | The name people see in FLEX+ |
| **Reporting interval** | Five minutes, unless you need another |
| **Device key** | **Certificate signing request**, made on your computer as below |

Adding the device links it to no asset yet, and raises no alarm while it is silent. You link it
in [step 7](#link-the-board-to-its-assets), once it reports.

The board takes its key compiled into its firmware, so make the key and the request on the
computer you flash from, in a folder of its own, for example `~/esphome/flexplus-ct/bundle/`:

```sh
openssl req -new -newkey rsa:2048 -nodes -keyout private-key.pem -out device.csr -subj "/CN=<thing>"
```

Choose `device.csr` in the dialog and download `certificate.pem`, `AmazonRootCA1.pem` and
`thing.json` into the same folder, one by one or with **Download all as ZIP**, which you then
unpack there. With the `private-key.pem` you made, that is the bundle.

When the board needs a new certificate later, because its identity was revoked, the key was lost
or the bundle leaked, it keeps its device id: on the device's page in FLEX+ choose **Issue
identity**, with the same `device.csr` or a new one, and do steps 5 and 6 again with the new
bundle.

A board with a relay is also linked as an actuator, but only once it is connected: FLEX+ sends
it the constraints at that moment. That is [step 7](#link-the-relay). Do not link a board without
a relay. If someone does, FLEX+ shows the constraints as refused, naming the switch id.

## 5. Try the bundle from your computer

Before the bundle goes onto the board, check that it connects. In the bundle folder, with the
`endpoint` from `thing.json`:

```sh
mosquitto_sub -h <endpoint> -p 8883 --cafile AmazonRootCA1.pem --cert certificate.pem --key private-key.pem -i <thing> -t '<thing>/ems/cmd' -q 1 -d
```

`CONNACK (0)` followed by `SUBACK` means the endpoint, the certificate, the key and the device id
are right. Stop it with Ctrl-C before the board connects: the two share the client id, and the
broker throws one out for the other. While it runs, the `config` FLEX+ sent at registration may
show up here.

## 6. Connect the board to FLEX+

1. **Write the bundle into `secrets.yaml`:**

    ```sh
    python3 bundle-to-secrets.py ~/esphome/flexplus-ct/bundle
    ```

    It adds `flexplus_endpoint`, `flexplus_root_ca`, `flexplus_certificate` and
    `flexplus_private_key`, leaves the rest of `secrets.yaml` as it is, and makes the file
    readable for you only. It stops with a warning when the bundle's device id is not the
    `thing_name` in `flexplus-ct.yaml`.

2. **Switch the broker.** In `flexplus-ct.yaml`, swap the two `connection` lines:

    ```yaml
      # connection: !include packages/connect-local.yaml
      connection: !include packages/connect-flexplus.yaml
    ```

3. **Flash it**, over USB or, if you kept the `ota` line, over Wi-Fi:

    ```sh
    esphome run flexplus-ct.yaml
    ```

4. **Watch the log.** Within a minute the MQTT client says it is connected, and the board
   sends its start state, now to FLEX+:

    ```
    -> esp32-ct-a1b2c3/ems/state {"v":1,"reduced":false,"reason":"no_rules","ts":1796640000}
    ```

    The board forgot the 60-second interval and the rules of your test when it started with
    `connect-flexplus.yaml`: they were the test's, not FLEX+'s. So it also says `no_config`,
    which asks FLEX+ for the interval it was registered with. FLEX+ answers within a minute, and
    the log shows the `config` arrive and be answered, with the info message after it:

    ```
    -> esp32-ct-a1b2c3/ems/state {"v":1,"reduced":false,"reason":"no_config","ts":1796640000}
    -> esp32-ct-a1b2c3/ems/info {"v":1,"ts":1796640000,"model":"esp32-ct","fw":"2.1.0"}
    <- cmd {"type":"config","id":"...","report_interval_seconds":300}
    -> esp32-ct-a1b2c3/ems/state {"v":1,"reduced":false,"reason":"config","ts":1796640060,"id":"..."}
    -> esp32-ct-a1b2c3/ems/info {"v":1,"ts":1796640060,"model":"esp32-ct","fw":"2.1.0"}
    ```

    If no `config` arrives within a few minutes, choose **Send interval again** on the device's
    page in FLEX+
    ([Send the interval again](../../../docs/register-in-flexplus.md#send-the-interval-again)).
    What the board holds from FLEX+ it keeps across restarts and new firmware, as long as it
    stays on `connect-flexplus.yaml`.

5. **Keep the key safe.** The key is now in the board's firmware, and also in `secrets.yaml` and
   in ESPHome's build folder `.esphome/` on your computer. Keep that folder private, off shared
   drives and out of every repository. Delete the loose `private-key.pem` once the board
   connects, or keep one copy in a password manager. See
   [Keep the key safe](../../../docs/register-in-flexplus.md#keep-the-key-safe).

## 7. Check it in FLEX+

On the project's **Devices** page, open the board:

1. **Last seen** shows a time, and **Last state** reads "No reporting interval set" until FLEX+
   has sent the interval, and "Reporting interval stored" after the board answered it. The info
   message does not move **Last seen**: only reports and state messages do.
2. **The first report** arrives at the next multiple of the reporting interval on the board's
   clock, :00, :05, :10 and so on for five minutes. It has the energy counters and no power yet;
   power comes from the second report on.
3. **Status** turns **Online**.
4. **The live view.** Choose **Live**. With a load through a clamp, its phase or its channel
   shows the power and the current. Voltage and power factor stay empty: the board does not
   measure them.
5. **With channels**, the page lists them under **Channels**, by the names from the board's info
   message. They appear once FLEX+ has received that message, which the board sends after it
   answered the `config`.

[Check it works](../../../docs/check-it-works.md) has the rest, and what each failure looks like.

### Link the board to its assets

Registering made the device; linking tells FLEX+ what it measures.

- **In the phases form**, open the asset the board measures and choose **Add sensor**, the
  sensor kind **Device of this project**, and the board.
- **With channels**, link each channel to the asset whose circuit it measures: on the board's
  page choose **Link to an asset** next to the channel, or on the asset choose **Add sensor**
  and pick the channel. Until FLEX+ has the board's info message, **Add sensor** offers the
  board whole; wait until the channels show.

**Alarm when silent for (min)** is set with the link, and the alarm starts there: a board that is
registered and not linked raises none.

### Link the relay

Skip this without a relay.

Follow [Link a switch as an actuator](../../../docs/register-in-flexplus.md#link-a-switch-as-an-actuator),
with **Switch id** `0`. FLEX+ sends the constraints to the board. The board checks them against
its own ceilings, stores them, and answers; FLEX+ then shows them as confirmed.

The ceilings are in the firmware, so FLEX+ cannot widen them:

| Constraint | The board accepts |
|---|---|
| Longest reduction | 1 to 120 minutes |
| Shortest gap between reductions | 5 minutes or more |
| Most reduced minutes a day (UTC) | 1 to 480 |
| Heartbeat timeout | 2 to 15 minutes |
| Switch id | 0 |

To test, ask for a short reduction on the actuator in FLEX+ and release it. The relay switches
on, the contactor acts, and the actuator shows **Reduced**, then **Normal** again.

## From phases to channels

A board that reports phases can be changed to channels: set `report_form: channels`, give every
clamp a `key` and a `name`, and flash. This is what happens:

- **On the board**, each clamp's energy counter carries on: at its first start with channels,
  clamp 1's channel starts from the counter of L1, clamp 2's from L2 and clamp 3's from L3. The
  board keeps the old counters as they were, so going back to `phases` continues from them.
- **In FLEX+**, the readings the board sent as a total and as L1 to L3 stay with the board,
  where they are. Every channel starts empty: a channel's history begins with its first report.
- **The link to the asset.** An asset that was linked to the board has to be linked to one of
  its channels: the board no longer sends a total for it. Link each channel as
  [above](#link-the-board-to-its-assets).
- **The relay** stays with the board, and so does its link as an actuator. Nothing changes
  there.
- **The interval and the rules** are kept.

The wizard does the same when you choose "A circuit each" for a board that reported phases.

## Update a board that is installed

A board on your own network takes new firmware as in step 6: `esphome run flexplus-ct.yaml`,
over USB or, with the `ota` line, over Wi-Fi. A board somewhere else fetches it itself, when it
gets the profile's [`update` command](../../../spec/common-rules.md#update) with the address of
the firmware and its MD5. The board has to run firmware 2.1.0 or later for that, so one flashed
before then needs one more flash by hand.

1. **Build it**, in the board's folder, with its `secrets.yaml` and its calibration:

    ```sh
    esphome compile flexplus-ct.yaml
    md5 -q .esphome/build/<thing>/build/firmware.ota.bin     # Linux: md5sum
    ```

    The setup wizard does both with **Build the update**, in its step 6.
2. **Put `firmware.ota.bin` at an HTTPS address for this board alone**, one that stops working
   soon after. The file holds the board's private key and its Wi-Fi password, so it is never at
   a public address, and every board has a file of its own. The address is at most 512
   characters and may redirect.
3. **Send the command** on `<thing>/ems/cmd`:

    ```json
    {"type":"update","id":"update-1","url":"https://<address>","md5":"<the 32 digits>"}
    ```

The board answers `update` and fetches the file two seconds later. While it does, for a minute
or so, it reports and answers nothing. Then one of two things follows:

- **It restarts into the new firmware** and says how it started, as after any start, then
  `updated` with the id of the command, then its info with the new `fw`. The interval, the
  rules and the counters are kept.
- **It says `update_failed`** with that id, and runs the firmware it had: the download failed,
  the MD5 was another, or the new firmware did not reach FLEX+'s broker within 10 minutes of
  its start. In the last case the board restarted into the old firmware by itself, so a
  firmware with a wrong Wi-Fi password or a wrong certificate does not cost you the board.

It refuses with `bad_update` when the address does not start with `https://` or the MD5 is not
32 hexadecimal digits in lower case, and with `busy` while the relay is on for a reduction.

Two limits. A new firmware that crashes before it runs for a minute is left to the ESP32's own
bootloader, which starts the old one again only when it supports that: the board's log says
so at its start, on the line `Bootloader rollback`. And the board keeps two
firmwares at most, so the one it returns to is always the one right before the update.

## Calibrate the clamps

The calibration in [`packages/ct-clamp.yaml`](packages/ct-clamp.yaml) is for one SCT-013 board.
Another clamp, burden resistor or board reads differently, and every error ends up in FLEX+'s
energy totals. To make your own:

1. In `packages/board.yaml` set the logger to `level: DEBUG` and flash. The log then shows each
   clamp's raw value: `'L1 current' - Raw AC Value: 0.090A`, or the circuit's name in
   place of L1 (clamp 4 is L4, and so on).
2. Run loads you can measure with a reference, a clamp meter or a plug-in energy meter, from
   nothing to the most the circuit carries. Note the raw value and the reference current for
   each.
3. Put the pairs under `calibrate_linear`, raw on the left and amps on the right, and set the
   logger back to `INFO`.

## What the relay does on its own

- **It switches off by itself** when the end time of a reduction passes, when the longest
  reduction or the daily cap is reached, and when the board has not heard from FLEX+ for the
  heartbeat timeout. None of this needs the connection to FLEX+.
- **The longest reduction does not depend on the time server.** The board also measures it on its
  own counter, which runs whatever its clock says.
- **A clock that goes back more than 5 seconds ends a reduction**, as a clock that is lost does,
  because the end time and the heartbeat timeout would move away with it. The state says
  `time_not_synced`, and FLEX+ can ask again once the shortest gap has passed. Smaller steps are
  ordinary corrections and change nothing.
- **The gap between reductions and the daily cap are only as good as the clock.** The board counts
  them on the clock from the time server. When that clock was wrong and is corrected, the board
  starts the gap over, and keeps the minutes it counted for the rest of the day (UTC).
- **It is off at every start**, a power cut and new firmware included.
- **The board keeps the rules**, the day's reduced minutes and the end of the last reduction
  across a restart, so a restart does not reset the daily cap or the gap between reductions.
- **Someone switching it off in Home Assistant** ends the reduction; FLEX+ shows "Relay switched
  off outside the script". Someone switching it on there does nothing: the board switches it off
  again at once.
- **There is no timer outside the firmware.** The profile recommends one that switches the relay
  off even when the firmware has stopped, and this board has none: its own counter is part of the
  firmware. When the firmware hangs, the chip's watchdog restarts the board after about 5
  seconds, and the restart switches the relay off.

## What the board can and cannot measure

- **Consumption only.** A clamp measures the size of the current, not its direction. The board
  counts every watt as import and its export counter stays 0. On a circuit that feeds power
  back, solar panels or a battery, FLEX+ would count the export as consumption: do not use it
  there.
- **Power is estimated.** The board multiplies the current by `mains_voltage`, which assumes the
  voltage is nominal and the power factor 1. For resistive loads that is close; for motors,
  heat pumps and power supplies it reads high. A meter that measures voltage, such as the
  [Shelly Pro 3EM](../../shelly/pro-3em/README.md), is the choice where accuracy matters.
- **Energy across a restart.** The counters are written to the board's flash at every report and
  at a clean restart, each channel's under its own key. After a power cut the board loses the energy since its last report, at
  most one reporting interval, and the counters carry on from there.
- **The clock.** The board reports only once NTP has set its clock. ESPHome cannot tell when a
  set clock later loses its time server, so the board keeps reporting on its own clock until it
  restarts. A reduction goes on in that case too, and still ends in time: at the end FLEX+ gave
  it on the board's clock, and at the longest reduction on the board's own counter.

## When something is wrong

| What you see | What it means and what to do |
|---|---|
| `esphome config` says `secret ... not defined` | An entry is missing from `secrets.yaml`. With `connect-flexplus.yaml`, run `bundle-to-secrets.py` (step 6) |
| The log shows `[W][mqtt]` lines with a TLS or connection error | The broker refuses the board. Run step 5 again from your computer: when that connects and the board does not, check `thing_name` against `thing.json` and that the board reaches port 8883. See [the certificate is refused](../../../docs/check-it-works.md#the-certificate-is-refused) |
| The board connects and drops again every few seconds | Another client uses the same device id: a `mosquitto_sub` from step 5 still running, or a second board with the same bundle |
| Only `-x` lines, never `->` | The board is not connected to the broker. With `connect-local.yaml`, check `local_broker` in `secrets.yaml` and that Mosquitto was started with `local-broker.conf` |
| In FLEX+ the board's **Last seen** moves, and its channels show nothing | FLEX+ rejects the reports, because the newest info message it has does not declare those channels: it got none, or one from before you added a clamp. Choose **Send interval again** on the device's page: the board sends its info message right after it answers |
| The log says a channel key or name is not allowed | The `key` or `name` of that clamp breaks the rules of step 2, or two clamps have the same key. That clamp is not reported until it is fixed |
| State messages arrive but no reports | No interval held (send a `config`), or the clock is not set: the network blocks NTP. The live view refuses with `time_not_synced` in that case too |
| The live view shows nothing, and the log no `<- cmd` | The board does not get the `watch`: check that `thing_name` is the device id registered in FLEX+ |
| A `reduce` is answered `no_rules` on a board with a relay | The board holds no rules. At FLEX+, link it as an actuator (step 7). In the local test, send the `rules` first |
| `rules_above_ceiling` with `"field":"switch_id"` | The `relay` entry in `flexplus-ct.yaml` is still commented out, or the rules name another switch than 0 |
| The relay is on after a start, and off when reduced | The relay board is active low: set `relay_inverted` to `"true"` |
| A phase or a channel reads 0 with a load on it | The clamp is around the whole cable, or on the wrong pin. With `DEBUG` logging, check its raw value changes with the load |
| Power is far off a reference meter | Calibrate the clamp, and check `mains_voltage` |
