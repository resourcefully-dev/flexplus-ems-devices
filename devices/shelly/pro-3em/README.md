# Shelly Pro 3EM on FLEX+

How to take a Shelly Pro 3EM, with or without its Switch add-on, from the box to a meter that
reports to FLEX+ and, with the add-on, a relay that FLEX+ may switch. Everything is done in the
meter's own web interface and in the FLEX+ app. No Shelly smartphone app and no Shelly Cloud
account is involved.

Two scripts in this folder do the work, and they run on the meter itself:

| Script | What it does |
|---|---|
| [`meter.js`](meter.js) | Speaks the [FLEX+ MQTT profile](../../../spec/README.md), version 1. It reads the meter's counters and reports them on a fixed clock, serves the live view, and drives the add-on's relay within the limits FLEX+ sends and the ceilings the script holds itself |
| [`watchdog.js`](watchdog.js) | Checks every minute that the meter script still runs, starts it again when it does not, and tells FLEX+ that it did |

## What you need

- A Shelly Pro 3EM (model code starting with `SPEM-003`) with its current transformers.
- For switching: the Shelly Pro 3EM Switch add-on, and a contactor for the circuit it switches.
- Firmware 1.4.2 or later on the meter. The scripts are run on firmware 2.0.1.
- A network for the meter, Ethernet or Wi-Fi, that lets it connect out on port 8883 and reach a
  time server.
- A computer on the same network, with a browser. Two steps are easier with `openssl` and
  `curl`, which macOS and Linux have and Windows 10 and later mostly do.
- An owner of the FLEX+ workspace, to register the meter.

The steps, in the order to do them:

1. [Wire the meter](#1-wire-the-meter)
2. [Open the web interface and update the firmware](#2-open-the-web-interface-and-update-the-firmware)
3. [Set the basics](#3-set-the-basics)
4. [Enable the Switch add-on](#4-enable-the-switch-add-on)
5. [Register the meter in FLEX+](#5-register-the-meter-in-flex)
6. [Install the certificate](#6-install-the-certificate)
7. [Store the reporting interval](#7-store-the-reporting-interval)
8. [Set MQTT](#8-set-mqtt)
9. [Install the scripts](#9-install-the-scripts)
10. [Restart and check](#10-restart-and-check)
11. [Link the relay in FLEX+](#11-link-the-relay-in-flex)

Menu names in the web interface differ a little between firmware versions. Where a setting is
hard to find, this manual also gives it as an address you can open in the browser, of the form
`http://<meter address>/rpc/...`, which works on every firmware. Once the meter has a password,
the browser asks for it: the user is `admin`.

## 1. Wire the meter

Have a qualified electrician do this, following Shelly's own installation guide for the Pro 3EM
and the Switch add-on. Two points matter to FLEX+:

- **Consumption reads positive.** FLEX+ counts energy flowing from the grid into the measured
  load as import, positive, and energy flowing back as export, negative. Mount each current
  transformer on its own phase and in the direction Shelly's guide gives for that, and check it
  in step 10.
- **The relay is off in normal operation.** The script treats the add-on's relay switched on as
  "reduced". The relay starts off when the meter powers up, the script switches it off whenever
  it starts, and every safeguard ends with the relay off. So wire the contactor in such a way
  that the load runs normally while the relay is off, and that switching the relay on cuts the
  circuit (or, for a load FLEX+ should switch on rather than off, starts it). A meter that
  loses power or its connection then leaves the load as it normally is.

Seat the add-on on the meter before you power it.

## 2. Open the web interface and update the firmware

1. Power the meter and connect it to your network with an Ethernet cable. Find its address in
   your router's list of devices and open `http://<meter address>` in a browser.

   Without a cable, join your computer to the meter's own Wi-Fi hotspot, named
   `ShellyPro3EM-` and a code, which has no password, and open `http://192.168.33.1`.
2. Note the **device id**, for example `shellypro3em-0070074ea1dc`. It is on the meter's
   sticker and in the web interface under the device information;
   `http://<meter address>/rpc/Shelly.GetDeviceInfo` shows it as `id`. FLEX+ will know the
   meter by this id.
3. In the settings, under **Firmware**, install the stable update when one is offered and wait
   for the meter to restart. It needs 1.4.2 or later.

## 3. Set the basics

All of these are in the meter's settings.

| Setting | Value | Why |
|---|---|---|
| Authentication | Set a password. Store it in a password manager | Without one, anyone on the network can change the meter and read its key |
| Wi-Fi | The site's network, when the meter does not stay on Ethernet | |
| Access point (the meter's own hotspot) | Off, once the meter is on your network | An open hotspot lets anyone nearby reach the meter |
| Cloud | Off | The meter reports to FLEX+, not to Shelly Cloud |
| Bluetooth | Off | Not used |
| Meter profile | Triphase | The script reads the three-phase meter. With the other profile the meter has no such readings |

The meter sets its clock from a time server on its own. Leave that as it is, and make sure the
network lets it out: the script sends no readings until the clock is set.

## 4. Enable the Switch add-on

Skip this step for a meter without the add-on.

The add-on has to show up on the meter as a switch with id 100. In the settings, choose the
add-on, select the Pro output (Switch) add-on, restart, add its relay as a digital output, and
restart again.

If you cannot find it in the menus, open these four addresses in the browser, one after the
other, and wait for the meter to come back after each restart:

```
http://<meter address>/rpc/Sys.SetConfig?config={"device":{"addon_type":"prooutput"}}
http://<meter address>/rpc/Shelly.Reboot
http://<meter address>/rpc/ProOutputAddon.AddPeripheral?type="digital_out"&attrs={"cid":100}
http://<meter address>/rpc/Shelly.Reboot
```

Check: `http://<meter address>/rpc/Shelly.GetStatus` now lists `switch:100`. When the add-on is
enabled but no `switch:100` shows up, the add-on is not seated properly: power the meter off,
reseat it, power on and repeat.

Then, in the settings of that switch, set what it does at power-on to **off**, and switch it
off.

## 5. Register the meter in FLEX+

Follow [Register in FLEX+](../../../docs/register-in-flexplus.md) with these values:

| Field | Value for a Pro 3EM |
|---|---|
| **Sensor kind** | **FLEX+ MQTT device**. The kind **Shelly EM** issues no certificate; it is for meters the FLEX+ team prepared itself |
| **Device id** | The meter's device id from step 2, exactly as written |
| **Reporting interval** | Five minutes, unless you need another. Remember it for step 7 |
| **Device key** | **Certificate signing request**, made on your computer as below. Or **Generate a key** |

The meter cannot make a certificate signing request itself, so make the key and the request on
the computer you set the meter up from:

```sh
openssl req -new -newkey rsa:2048 -nodes -keyout private-key.pem -out device.csr -subj "/CN=<device id>"
```

Choose `device.csr` in the dialog. You end up with four files: `certificate.pem`,
`AmazonRootCA1.pem` and `thing.json` from FLEX+, and the `private-key.pem` you just made (or
downloaded, with a generated key). Keep them in a folder outside any shared drive.

## 6. Install the certificate

In the meter's settings, open the TLS configuration and upload three files:

| The meter asks for | Upload |
|---|---|
| Custom CA bundle (user CA) | `AmazonRootCA1.pem` |
| Client certificate | `certificate.pem` |
| Client key | `private-key.pem` |

Once the meter holds the key, delete the other copies of `private-key.pem`, or keep one in a
password manager. See [Keep the key safe](../../../docs/register-in-flexplus.md#keep-the-key-safe).

## 7. Store the reporting interval

The script reads its reporting interval from the meter's own key-value store, under the key
`flexplus_config`. Without it the script reports nothing. Store the interval you registered in
step 5, in seconds. The value has to be stored as text, which this command does:

```sh
curl --digest -u admin:<meter password> -X POST http://<meter address>/rpc -d '{"id":1,"method":"KVS.Set","params":{"key":"flexplus_config","value":"{\"report_interval_seconds\":300}"}}'
```

The interval is one of 60, 75, 90, 100, 150, 180, 225, 300, 450 or 900 seconds, and it has to
be the one FLEX+ holds for the meter.

Without a command line, skip this step and let FLEX+ send the interval once the meter is
connected: [Register in FLEX+](../../../docs/register-in-flexplus.md#register-on-the-day-you-install)
says how. The script stores what FLEX+ sends, and keeps it across restarts.

## 8. Set MQTT

In the meter's settings, under **MQTT**:

| Setting | Value | Name in `MQTT.GetConfig` |
|---|---|---|
| Enable MQTT | On | `enable` |
| Server | `<endpoint>:8883`, with `endpoint` from `thing.json` | `server` |
| Client id | The device id | `client_id` |
| MQTT prefix | The device id | `topic_prefix` |
| Username and password | Empty | `user` |
| TLS (SSL connectivity) | The user or custom CA, the one you uploaded in step 6. Not "no validation", and not the built-in CA list | `ssl_ca`: `user_ca.pem` |
| Use client certificate | On | `use_client_cert` |
| RPC over MQTT | On | `enable_rpc` |
| RPC status notifications over MQTT | Off | `rpc_ntf` |
| Generic status update over MQTT | Off | `status_ntf` |
| MQTT control | Off | `enable_control` |

The device id is the default for the client id and the prefix; check that both are still
exactly it. The script publishes under the prefix, and FLEX+'s broker refuses a client id other
than the device id.

The three "off" settings matter:

- With the status notifications on, the meter publishes its own messages next to the script's.
  FLEX+ does not read them.
- With MQTT control on, the meter announces itself on a topic outside its own, and FLEX+'s
  broker disconnects a device that does. It would also let a message move the relay around the
  script's limits.

Save, and do not restart yet.

`http://<meter address>/rpc/MQTT.GetConfig` shows what the meter holds, under the names in the
last column.

## 9. Install the scripts

FLEX+'s own installer uploads the scripts with their comment lines emptied, which saves the
meter's small script memory and keeps line numbers as they are. Do the same. In this folder:

```sh
sed -E 's|^[[:space:]]*//.*$||' meter.js > meter.upload.js
sed -E 's|^[[:space:]]*//.*$||' watchdog.js > watchdog.upload.js
```

Then, in the web interface under **Scripts**:

1. Create a script named exactly `flexplus-meter`. Paste the whole content of
   `meter.upload.js` and save.
2. Create a script named exactly `flexplus-watchdog`. Paste the whole content of
   `watchdog.upload.js` and save.
3. Turn on **Run on startup** for both.
4. Start `flexplus-meter`, then `flexplus-watchdog`.

The names matter: the watchdog looks for a script called `flexplus-meter`.

## 10. Restart and check

Restart the meter from its settings. Then:

1. **On the meter.** `http://<meter address>/rpc/MQTT.GetStatus` says `"connected": true`
   within a minute or two, and both scripts show as running under **Scripts**.
2. **In FLEX+.** On the asset, under **Sensors**, the meter's **Last seen** shows a time and
   its **Last state** reads "No constraints on device". That is the normal state of a meter
   that is not linked as an actuator.
3. **The first report** arrives at the next multiple of the reporting interval on the meter's
   clock: :00, :05, :10 and so on for five minutes. It has energy counters and no power yet;
   power comes from the second report on.
4. **The live view.** Choose **Live** on the meter in FLEX+. With a load running, power is
   positive on each phase that carries it. A phase that reads negative while it consumes has
   its current transformer the wrong way round.

[Check it works](../../../docs/check-it-works.md) has the rest, and what each failure looks
like.

## 11. Link the relay in FLEX+

Skip this for a meter without the add-on.

Follow [Link a switch as an actuator](../../../docs/register-in-flexplus.md#link-a-switch-as-an-actuator),
with **Switch id** `100`. FLEX+ sends the constraints to the meter. The script checks them
against its own ceilings, stores them, and answers; FLEX+ then shows them as confirmed.

The ceilings are in the script, so FLEX+ cannot widen them:

| Constraint | The script accepts |
|---|---|
| Longest reduction | 1 to 120 minutes |
| Shortest gap between reductions | 5 minutes or more |
| Most reduced minutes a day (UTC) | 1 to 480 |
| Heartbeat timeout | 2 to 15 minutes |
| Switch id | A switch the meter has: 100 for the add-on |

To test, ask for a short reduction on the actuator in FLEX+ and release it. The relay switches
on, the contactor acts, and the actuator shows **Reduced**, then **Normal** again.

## What the meter does on its own

Once it runs, the meter needs no attention. It helps to know what it does without being asked:

- **It releases the relay by itself** when the end time of a reduction passes, when the longest
  reduction or the daily cap is reached, when it has not heard from FLEX+ for the heartbeat
  timeout, and when its clock loses its time source.
- **It starts with the relay off.** Every start of the meter or of the script switches the
  relay off, a power cut included.
- **The firmware is the backstop.** Every time the script switches the relay on, it also gives
  the firmware a timer that switches it off again at the end time or the longest reduction,
  whichever comes first. That timer runs even if the script has stopped.
- **It keeps its settings.** The reporting interval, the constraints and the day's reduced
  minutes are stored on the meter and survive a restart.
- **Someone switching the relay off in the web interface** ends the reduction; FLEX+ shows
  "Relay switched off outside the script". Do not switch the relay on by hand: the script does
  not count it as a reduction, and none of its limits apply.

## Updating the scripts

When this folder has a newer `meter.js` or `watchdog.js`:

1. Pick a moment when the relay is not reduced. Restarting the meter script switches the relay
   off.
2. Make the upload files again as in step 9.
3. In the web interface under **Scripts**, stop `flexplus-watchdog` first, then
   `flexplus-meter`. In that order, so the watchdog does not start the meter script halfway.
4. Replace the code of each script with the new upload file and save.
5. Start `flexplus-meter`, then `flexplus-watchdog`. Check that **Run on startup** is still on
   for both.

The meter's stored interval and constraints stay. Its first report after the restart has no
power, as after any start.

## When something is wrong

| What you see | What it means and what to do |
|---|---|
| A script stops right after it starts, and its log says "no MQTT topic prefix" | MQTT is not configured, or the prefix is empty. Do step 8, then start the script |
| `MQTT.GetStatus` stays `"connected": false` | The connection is refused. Check the server, the client id, the three files of step 6 and port 8883 on the network; see [the certificate is refused](../../../docs/check-it-works.md#the-certificate-is-refused) |
| The meter connects and drops again every few seconds | MQTT control is on (step 8), the prefix is not the device id, or a second device uses the same certificate |
| Last state in FLEX+: "No reporting interval set" | The meter holds no interval. Do step 7 |
| Last state: "No constraints on device" | Normal until the meter is linked as an actuator (step 11) |
| FLEX+ shows the constraints as refused, naming the switch id | The meter has no switch with that id. With the add-on it is 100; check step 4 |
| Last state: "Restarted by the watchdog" | The meter script had stopped and the watchdog started it again, which switches the relay off. Once is no concern. When it keeps happening, update the firmware and the scripts |
| Last state: "Device error in report", with the error "no emdata" | The script could not read the meter's counters for one report and skipped it. No energy is lost: the next report's counters include it. When every report fails, check the meter profile (step 3) |
| Last state: "Device error in" another part | The script caught an error in that part and carried on. The text after it is the firmware's own error |
| No readings, and the live view shows nothing | The meter's clock is not set. Check that the network lets it reach a time server |

The scripts print to the meter's own log as well, which the web interface shows on the script's
page while it runs.

## Where these scripts come from

The two scripts are developed and tested in the FLEX+ codebase, together with the simulator
that runs them, and published here from there. This folder holds copies, byte for byte. So:

- **Propose a change** as an issue or a pull request here; it is applied and tested in FLEX+
  first and then published here.
- **Maintainers** check that the copies still match with
  [`tools/check-shelly-scripts.sh`](../../../tools/check-shelly-scripts.sh), given the path of
  a FLEX+ checkout, and update them with the same script and `--update`.
