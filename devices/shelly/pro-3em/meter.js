// FLEX+ meter on the FLEX+ MQTT profile v1 (spec/ in flexplus-ems-devices; the manual beside this
// file there covers the Shelly). No hoisting; nested anonymous callbacks crash the device. On is reduced.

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
function setSwitch(on, seconds) {
	let params = { id: rules.switch_id, on: on };
	if (on) {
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

// A reading the EM status lacks is left out; without power_w the message is skipped.
function live() {
	try {
		let t = now();
		if (t === null || t >= watchUntil) {
			Timer.clear(watchTimer);
			watchTimer = null;
			watchUntil = 0;
			return;
		}
		let em = Shelly.getComponentStatus("em", 0);
		let message = { v: 1, ts: t, power_w: em.total_act_power };
		for (let i = 0; i < 4; i++) {
			for (let j = 0; j < 3; j++) {
				let value = em[PHASES[j] + "_" + LIVE[i][0]];
				if (typeof value === "number") {
					message[LIVE[i][1] + "_l" + (j + 1)] = value;
				}
			}
		}
		if (typeof message.power_w === "number" && MQTT.isConnected()) {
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

// Average W since the last report, to 0.1 W; null without one before ts or if a counter fell.
function sample(ts) {
	let data = Shelly.getComponentStatus("emdata", 0) || {};
	let p = last && last.ts < ts ? last : {};
	let message = { v: 1, ts: ts };
	for (let i = 0; i < 4; i++) {
		let s = SERIES[i];
		let imported = "energy_import_wh" + s[2];
		let exported = "energy_export_wh" + s[2];
		if (typeof data[s[0]] !== "number" || typeof data[s[1]] !== "number") {
			failed("report", "no emdata");
			return;
		}
		message[imported] = data[s[0]];
		message[exported] = data[s[1]];
		let up = message[imported] - p[imported];
		let down = message[exported] - p[exported];
		let watts = ((up - down) * 3600) / (ts - p.ts);
		message["power_w" + s[2]] =
			up >= 0 && down >= 0 ? Math.round(watts * 10) / 10 : null;
	}
	if (MQTT.isConnected()) {
		MQTT.publish(topic("telemetry"), JSON.stringify(message), 1, false);
	}
	last = message;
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

// The backstop's own switch-off at until or the maximum duration lands here before check().
function onStatus(event) {
	try {
		let mine = reduced && event.component === "switch:" + rules.switch_id;
		if (mine && event.delta.output === false) {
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

function onMqttConfig(result, code) {
	try {
		if (code !== 0 || !result.topic_prefix) {
			print("flexplus: no MQTT topic prefix");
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
