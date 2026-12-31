// FLEX+ meter on the FLEX+ MQTT profile v1 (spec/ in flexplus-ems-devices; the manual beside this
// file there covers the Shelly). No hoisting; nested anonymous callbacks crash the device.

let SCRIPT_VERSION = "1.0.0";
let RULES_KEY = "flexplus_rules";
let CONFIG_KEY = "flexplus_config";
// {day: its 00:00 UTC, seconds: reduced in it, end: the last reduction's end}, unix s.
let DAY_KEY = "flexplus_day";
// switch_id stays last: ruleFault tests index 4 for it, and the loops over these count to 5.
let RULE_NAMES = [
	"max_reduce_minutes",
	"min_gap_minutes",
	"daily_cap_minutes",
	"heartbeat_timeout_minutes",
	"switch_id"
];
// Minutes; only a script update changes them, so the EMS cannot cut a circuit without limit.
// The API validates the same bounds.
let MAX_REDUCE = 120;
let MAX_DAILY_CAP = 480;
let MIN_HEARTBEAT_TIMEOUT = 2;
let MAX_HEARTBEAT_TIMEOUT = 15;
let MIN_GAP = 5;
// [lowest, highest] per RULE_NAMES entry; -1 is unbounded.
let BOUNDS = [
	[1, MAX_REDUCE],
	[MIN_GAP, -1],
	[1, MAX_DAILY_CAP],
	[MIN_HEARTBEAT_TIMEOUT, MAX_HEARTBEAT_TIMEOUT],
	[0, -1]
];
// [EMData import Wh, export Wh, profile key suffix]
let SERIES = [
	["a_total_act_energy", "a_total_act_ret_energy", "_l1"],
	["b_total_act_energy", "b_total_act_ret_energy", "_l2"],
	["c_total_act_energy", "c_total_act_ret_energy", "_l3"],
	["total_act", "total_act_ret", ""]
];
let PHASES = ["a", "b", "c"];
// [EM status name per phase, live key]
let LIVE = [
	["act_power", "power_w"],
	["voltage", "voltage_v"],
	["current", "current_a"],
	["pf", "power_factor"]
];

let prefix = null;
let rules = null;
let interval = null;
let reportTimer = null;
let reportDue = null;
let last = null;
let reduced = false;
let since = 0;
let until = 0;
let lastRelease = 0;
let lastHeartbeat = 0;
let lastState = null;
let watchUntil = 0;
let watchTimer = null;
// Reduced seconds in UTC day usedDay, up to accruedAt, the last synced check while reduced.
let usedDay = -1;
let used = 0;
let accruedAt = 0;
let savedAt = 0;
// 5-s check() ticks to the next device_error; 13 is over a minute.
let quiet = 0;
let deaf = false;
// What meters: 0 the three-phase EM, 1 EM1 channels, 2 switches with a meter of their own. On is
// reduced, but for kind 2, whose relay carries the load it meters: there off is reduced.
let kind = 0;
// The channels of kinds 1 and 2: channel i reports under the key c<i + 1>, never added up.
let n = 0;

function now() {
	return Shelly.getComponentStatus("sys").unixtime;
}

function topic(name) {
	return prefix + "/ems/" + name;
}

function newState(reason, id) {
	let state = { v: 1, reduced: reduced, reason: reason, ts: now() };
	if (id !== undefined) {
		state.id = id;
	}
	return state;
}

function sendState(state) {
	let text = JSON.stringify(state);
	if (MQTT.isConnected()) {
		MQTT.publish(topic("state"), text, 1, true);
	}
	return text;
}

function publishState(reason, id, key, value) {
	let state = newState(reason, id);
	if (key !== undefined) {
		state[key] = value;
	}
	lastState = sendState(state);
}

function failed(where, e) {
	print("flexplus: " + where + ": " + e);
	if (quiet > 0 || prefix === null) {
		return;
	}
	quiet = 13;
	try {
		let state = newState("device_error");
		state.where = where;
		state.error = String(e).slice(0, 80);
		sendState(state);
	} catch (_e) {
		print("flexplus: unsent");
	}
}

function onDone(_result, code, message) {
	if (code !== 0) {
		print("flexplus: " + message);
	}
}

// toggle_after: the firmware releases even if the script dies.
function setSwitch(cut, seconds) {
	let params = { id: rules.switch_id, on: cut === kind < 2 };
	if (cut) {
		params.toggle_after = seconds;
	}
	Shelly.call("Switch.Set", params, onDone);
}

function accrue(t) {
	let day = Math.floor(t / 86400);
	if (day !== usedDay) {
		usedDay = day;
		used = 0;
	} else if (reduced) {
		used = used + t - accruedAt;
	}
	accruedAt = t;
}

// While reduced, t is when the reduction counts as ended if the script stops.
function save(t) {
	savedAt = t;
	let value = JSON.stringify({ day: usedDay * 86400, seconds: used, end: t });
	Shelly.call("KVS.Set", { key: DAY_KEY, value: value }, onDone);
}

function capLeft(t) {
	accrue(t);
	return rules.daily_cap_minutes * 60 - used;
}

function heartbeatLost(t) {
	return t - lastHeartbeat > rules.heartbeat_timeout_minutes * 60;
}

function maxEnd() {
	return since + rules.max_reduce_minutes * 60;
}

// Without a clock the reduction ends at the last synced check.
function stop() {
	if (reduced) {
		let t = now() || accruedAt;
		accrue(t);
		reduced = false;
		lastRelease = t;
		save(t);
	}
	setSwitch(false, 0);
}

function release(reason, id) {
	stop();
	publishState(reason, id);
}

function releaseReason(t) {
	if (t === null) {
		return "time_not_synced";
	}
	if (heartbeatLost(t)) {
		return "heartbeat_timeout";
	}
	if (t >= maxEnd()) {
		return "max_duration";
	}
	if (capLeft(t) <= 0) {
		return "daily_cap";
	}
	return t >= until ? "until_passed" : null;
}

// Also re-arms a report an error dropped. When no rule releases, capLeft() accrued to t.
function check() {
	if (quiet > 0) {
		quiet--;
	}
	try {
		if (reportTimer === null && interval !== null) {
			armReport();
		}
		if (deaf) {
			onConnect();
		}
		let t = now();
		let reason = reduced ? releaseReason(t) : null;
		if (reason !== null) {
			release(reason);
		} else if (reduced && t - savedAt >= 60) {
			save(t);
		}
	} catch (e) {
		failed("check", e);
	}
}

function rejection(command, t) {
	if (t === null) {
		return "time_not_synced";
	}
	if (typeof command.until !== "number" || command.until <= t) {
		return "bad_until";
	}
	if (heartbeatLost(t)) {
		return "no_heartbeat";
	}
	if (reduced && t >= maxEnd()) {
		return "max_duration";
	}
	if (!reduced && t - lastRelease < rules.min_gap_minutes * 60) {
		return "min_gap";
	}
	return capLeft(t) <= 0 ? "daily_cap" : null;
}

function reduce(command) {
	let t = now();
	let reason = rejection(command, t);
	if (reason !== null) {
		publishState(reason, command.id);
		return;
	}
	if (!reduced) {
		reduced = true;
		since = t;
	}
	until = command.until;
	setSwitch(true, Math.min(until, maxEnd()) - t);
	publishState("reduce", command.id);
}

function heartbeat(command) {
	let t = now();
	if (typeof command.ts !== "number") {
		publishState("bad_command", command.id);
	} else if (t !== null) {
		lastHeartbeat = Math.max(lastHeartbeat, Math.min(command.ts, t));
	}
}

// A reading the status lacks is left out; without power_w, or any channel's power, the message is skipped.
function live() {
	try {
		let t = now();
		if (t === null || t >= watchUntil) {
			Timer.clear(watchTimer);
			watchTimer = null;
			watchUntil = 0;
			return;
		}
		let em = kind ? {} : Shelly.getComponentStatus("em", 0);
		let message = { v: 1, ts: t };
		let ok = false;
		for (let j = 0; j < (kind ? n : 3); j++) {
			if (kind) {
				em = Shelly.getComponentStatus(kind < 2 ? "em1" : "switch", j) || {};
			}
			for (let i = 0; i < 4; i++) {
				let name = kind > 1 && i < 1 ? "apower" : LIVE[i][0];
				let value = em[kind ? name : PHASES[j] + "_" + name];
				if (typeof value === "number") {
					message[LIVE[i][1] + (kind ? "_c" : "_l") + (j + 1)] = value;
					ok = ok || (kind > 0 && i < 1);
				}
			}
		}
		if (!kind) {
			message.power_w = em.total_act_power;
			ok = typeof message.power_w === "number";
		}
		if (ok && MQTT.isConnected()) {
			MQTT.publish(topic("live"), JSON.stringify(message), 0, false);
		}
	} catch (e) {
		failed("live", e);
	}
}

function watch(command) {
	let t = now();
	let s = command.seconds;
	if (typeof s !== "number" || s % 1 !== 0 || s < 1 || s > 300) {
		publishState("bad_command", command.id);
	} else if (t === null) {
		publishState("time_not_synced", command.id);
	} else {
		watchUntil = Math.max(watchUntil, t + s);
		if (watchTimer === null) {
			watchTimer = Timer.set(2000, true, live);
		}
	}
}

// One meter's three keys under suffix s, the average in W since report p to 0.1 W: null without
// p or if a counter fell. False, and nothing set, when a counter is no number.
function put(message, p, s, up, down) {
	if (typeof up !== "number" || typeof down !== "number") {
		return false;
	}
	let imported = "energy_import_wh" + s;
	let exported = "energy_export_wh" + s;
	message[imported] = up;
	message[exported] = down;
	let more = up - p[imported];
	let less = down - p[exported];
	let watts = ((more - less) * 3600) / (message.ts - p.ts);
	message["power_w" + s] =
		more >= 0 && less >= 0 ? Math.round(watts * 10) / 10 : null;
	return true;
}

// A channel that cannot be read is left out; the EM's report needs its phases and totals all.
function sample(ts) {
	let p = last && last.ts < ts ? last : {};
	let message = { v: 1, ts: ts };
	let got = 0;
	let c = kind ? null : Shelly.getComponentStatus("emdata", 0) || {};
	for (let i = 0; i < (kind ? n : 4); i++) {
		let s = SERIES[kind ? 0 : i];
		if (kind) {
			c = Shelly.getComponentStatus(kind < 2 ? "em1data" : "switch", i) || {};
		}
		let a = c.aenergy || {};
		let r = c.ret_aenergy || {};
		let up = kind > 1 ? a.total : c[kind ? "total_act_energy" : s[0]];
		let down = kind > 1 ? r.total : c[kind ? "total_act_ret_energy" : s[1]];
		if (put(message, p, kind ? "_c" + (i + 1) : s[2], up, down)) {
			got++;
		}
	}
	if (got < (kind ? 1 : 4)) {
		failed("report", "no emdata");
		return;
	}
	if (MQTT.isConnected()) {
		MQTT.publish(topic("telemetry"), JSON.stringify(message), 1, false);
	}
	last = message;
}

// What a device with channels is and what each channel is called, by the name its component has
// on the device. Follows the start states, a reconnect's state and a config's answer.
function sendInfo() {
	if (!kind || !MQTT.isConnected()) {
		return;
	}
	let d = Shelly.getDeviceInfo();
	let type = kind < 2 ? "em1" : "switch";
	let message = { v: 1, ts: now(), model: d.app, fw: d.ver };
	for (let i = 0; i < n; i++) {
		let config = Shelly.getComponentConfig(type, i) || {};
		message["name_c" + (i + 1)] = (config.name || type + " " + i).slice(0, 32);
	}
	MQTT.publish(topic("info"), JSON.stringify(message), 1, false);
}

// A report carries the multiple it is for, also when its timer fires late.
function report() {
	reportTimer = null;
	try {
		let t = now();
		if (t !== null && reportDue !== null && t >= reportDue) {
			sample(t - (t % interval));
		}
		armReport();
	} catch (e) {
		failed("report", e);
	}
}

function armReport() {
	if (reportTimer !== null) {
		Timer.clear(reportTimer);
	}
	let t = now();
	reportDue = t === null ? null : t - (t % interval) + interval;
	let delay = t === null ? 10 : reportDue - t;
	reportTimer = Timer.set(delay * 1000, false, report);
}

function validInterval(s) {
	return typeof s === "number" && s % 1 === 0 && s >= 60 && 900 % s === 0;
}

function configure(command) {
	let seconds = command.report_interval_seconds;
	if (!validInterval(seconds)) {
		publishState("bad_config", command.id);
		return;
	}
	let value = JSON.stringify({ report_interval_seconds: seconds });
	Shelly.call("KVS.Set", { key: CONFIG_KEY, value: value }, onDone);
	if (seconds !== interval) {
		last = null;
	}
	interval = seconds;
	armReport();
	publishState("config", command.id);
	sendInfo();
}

// [reason, rule] for the first rule of r that is no whole number, out of BOUNDS or a switch the
// device lacks; else null.
function ruleFault(r) {
	for (let i = 0; i < 5; i++) {
		let v = r[RULE_NAMES[i]];
		let b = BOUNDS[i];
		if (typeof v !== "number" || v % 1 !== 0) {
			return ["bad_command", RULE_NAMES[i]];
		}
		let absent = i === 4 && !Shelly.getComponentStatus("switch:" + v);
		if (v < b[0] || (b[1] >= 0 && v > b[1]) || absent) {
			return ["rules_above_ceiling", RULE_NAMES[i]];
		}
	}
	return null;
}

// A reduction the new rules forbid ends at the next check(); one on another switch ends now.
function setRules(command) {
	let fault = ruleFault(command);
	if (fault !== null) {
		publishState(fault[0], command.id, "field", fault[1]);
		return;
	}
	let next = {};
	for (let i = 0; i < 5; i++) {
		next[RULE_NAMES[i]] = command[RULE_NAMES[i]];
	}
	let value = JSON.stringify(next);
	Shelly.call("KVS.Set", { key: RULES_KEY, value: value }, onDone);
	if (reduced && next.switch_id !== rules.switch_id) {
		stop();
	}
	rules = next;
	// A metering switch carries its load: off until now, it would leave the load without power.
	if (kind > 1 && !reduced) {
		setSwitch(false, 0);
	}
	publishState("rules", command.id, "rules", next);
}

function parseObject(text) {
	try {
		let value = JSON.parse(text);
		return typeof value === "object" ? value : null;
	} catch (_e) {
		return null;
	}
}

function onCommand(_topic, message) {
	try {
		let command = parseObject(message);
		// An unparsable command takes the bad-id branch below: 0 is no string.
		let id = command === null ? 0 : command.id;
		let type = command === null ? "" : command.type;
		if (id !== undefined && (typeof id !== "string" || id.length > 64)) {
			publishState("bad_command");
		} else if (type === "heartbeat") {
			heartbeat(command);
		} else if (type === "config") {
			configure(command);
		} else if (type === "watch") {
			watch(command);
		} else if (type === "rules") {
			setRules(command);
		} else if (rules === null) {
			publishState("no_rules", id);
		} else if (type === "reduce") {
			reduce(command);
		} else if (type === "release") {
			release("release", id);
		} else {
			publishState("bad_command", id);
		}
	} catch (e) {
		failed("onCommand", e);
	}
}

// The backstop's own switching at until or the maximum duration (off, but on for kind 2) lands
// here before check().
function onStatus(event) {
	try {
		let mine = reduced && event.component === "switch:" + rules.switch_id;
		if (mine && event.delta.output === kind > 1) {
			release(releaseReason(now()) || "switch_off");
		}
	} catch (e) {
		failed("onStatus", e);
	}
}

// A reconnect may drop the subscription; unsubscribe then throws.
function onConnect() {
	try {
		MQTT.unsubscribe(topic("cmd"));
	} catch (_e) {}
	try {
		deaf = true;
		MQTT.subscribe(topic("cmd"), onCommand);
		deaf = false;
		if (lastState !== null) {
			MQTT.publish(topic("state"), lastState, 1, true);
			sendInfo();
		}
	} catch (e) {
		failed("onConnect", e);
	}
}

function onRules(result, code) {
	try {
		rules = code === 0 ? parseObject(result.value) : null;
		if (rules !== null && ruleFault(rules) !== null) {
			rules = null;
		}
		if (rules === null) {
			publishState("no_rules");
		} else {
			release("boot");
		}
	} catch (e) {
		failed("onRules", e);
	}
}

function onConfig(result, code) {
	try {
		let config = code === 0 ? parseObject(result.value) : null;
		if (config === null || !validInterval(config.report_interval_seconds)) {
			publishState("no_config");
		} else {
			interval = config.report_interval_seconds;
			armReport();
		}
		sendInfo();
	} catch (e) {
		failed("onConfig", e);
	}
}

// Read before the rules, so no reduce comes first. A reduction the script stopped in ended at
// its last write; accrue() zeroes a count from an earlier day.
function onDay(result, code) {
	try {
		Shelly.call("KVS.Get", { key: RULES_KEY }, onRules);
		Shelly.call("KVS.Get", { key: CONFIG_KEY }, onConfig);
		let d = code === 0 ? parseObject(result.value) : null;
		if (d === null) {
			return;
		}
		if (
			typeof d.day !== "number" ||
			typeof d.seconds !== "number" ||
			typeof d.end !== "number"
		) {
			failed("onDay", "bad " + DAY_KEY);
			return;
		}
		usedDay = d.day / 86400;
		used = d.seconds;
		lastRelease = d.end;
	} catch (e) {
		failed("onDay", e);
	}
}

// A component the device lacks answers null; a firmware that throws instead means the same. Only
// detect() calls this, while prefix is null, so failed() prints and publishes nothing.
function status(type, id) {
	try {
		return Shelly.getComponentStatus(type, id);
	} catch (e) {
		failed(type, e);
		return null;
	}
}

// Sets kind and n; false when the device meters nothing this script reads.
function detect() {
	if (status("em", 0)) {
		return true;
	}
	kind = 1;
	while (n < 16 && status("em1data", n)) {
		n++;
	}
	if (n < 1) {
		kind = 2;
		let s = status("switch", 0) || {};
		while (n < 16 && s.aenergy) {
			n++;
			s = status("switch", n) || {};
		}
	}
	return n > 0;
}

function onMqttConfig(result, code) {
	try {
		let fault =
			code !== 0 || !result.topic_prefix ? "no MQTT topic prefix" : null;
		if (fault === null && !detect()) {
			fault = "no meter";
		}
		if (fault !== null) {
			print("flexplus: " + fault);
			Shelly.call("Script.Stop", { id: Shelly.getCurrentScriptId() });
			return;
		}
		prefix = result.topic_prefix;
		MQTT.setConnectHandler(onConnect);
		Shelly.addStatusHandler(onStatus);
		Timer.set(5000, true, check);
		Shelly.call("KVS.Get", { key: DAY_KEY }, onDay);
		if (MQTT.isConnected()) {
			onConnect();
		}
	} catch (e) {
		failed("onMqttConfig", e);
	}
}

Shelly.call("MQTT.GetConfig", {}, onMqttConfig);
