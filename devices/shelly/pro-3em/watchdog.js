// FLEX+ watchdog: starts the meter script again when it stopped and says so as a device_error
// (FLEX+ MQTT profile v1, spec/ in flexplus-ems-devices; the manual beside this file there covers
// the Shelly). No hoisting; nested anonymous callbacks crash the device. It never touches the relay.

let SCRIPT_VERSION = "1.0.0";
let METER = "flexplus-meter";
let prefix = null;

function failed(where, e) {
	print("flexplus-watchdog: " + where + ": " + e);
}

// The restarted meter publishes its retained boot state as it starts; a report sent before it would be replaced.
let REPORT_DELAY_MS = 10000;

function report() {
	try {
		if (!MQTT.isConnected()) {
			return;
		}
		let t = Shelly.getComponentStatus("sys").unixtime;
		let state = {
			v: 1,
			reduced: false,
			reason: "device_error",
			ts: t,
			where: "watchdog",
			error: "meter script restarted"
		};
		MQTT.publish(prefix + "/ems/state", JSON.stringify(state), 1, true);
	} catch (e) {
		failed("report", e);
	}
}

function onStart(_result, code) {
	try {
		if (code === 0) {
			Timer.set(REPORT_DELAY_MS, false, report);
		}
	} catch (e) {
		failed("onStart", e);
	}
}

function onStatus(result, code, _message, id) {
	try {
		if (code === 0 && result.running === false) {
			Shelly.call("Script.Start", { id: id }, onStart);
		}
	} catch (e) {
		failed("onStatus", e);
	}
}

function onList(result, code) {
	try {
		for (let i = 0; code === 0 && i < result.scripts.length; i++) {
			let script = result.scripts[i];
			if (script.name === METER) {
				Shelly.call("Script.GetStatus", { id: script.id }, onStatus, script.id);
			}
		}
	} catch (e) {
		failed("onList", e);
	}
}

function tick() {
	try {
		Shelly.call("Script.List", {}, onList);
	} catch (e) {
		failed("tick", e);
	}
}

function onMqttConfig(result, code) {
	try {
		if (code !== 0 || !result.topic_prefix) {
			print("flexplus-watchdog: no MQTT topic prefix");
			Shelly.call("Script.Stop", { id: Shelly.getCurrentScriptId() });
			return;
		}
		prefix = result.topic_prefix;
		Timer.set(60000, true, tick);
	} catch (e) {
		failed("onMqttConfig", e);
	}
}

Shelly.call("MQTT.GetConfig", {}, onMqttConfig);
