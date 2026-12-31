// The wizard's page. No build step and no library: h() makes elements, each step is a function
// that fills the page, and paint functions update what changes while a command runs.
"use strict";

const DOCS = "https://github.com/resourcefully-dev/flexplus-ems-devices/blob/main/";
const MANUAL = DOCS + "devices/esphome/ct-clamp/README.md";
const SHELLY_MANUAL = DOCS + "devices/shelly/pro-3em/README.md";
const STEP_NAMES = {
  "esp32-ct": ["Start", "Device type", "Connect the board", "Electrical data", "Network and passwords", "Check", "Connect to FLEX+"],
  shelly: ["Start", "Device type", "Find the Shelly", "Channels and switches", "Network and password", "Check", "Connect to FLEX+"],
};
const MAC = /Mac/.test(navigator.platform);
const INSTALL = {
  esphome: MAC ? "brew install esphome" : "pip install esphome",
  mosquitto: MAC ? "brew install mosquitto" : "sudo apt install mosquitto",
  mosquitto_sub: MAC ? "brew install mosquitto" : "sudo apt install mosquitto-clients",
  mosquitto_pub: MAC ? "brew install mosquitto" : "sudo apt install mosquitto-clients",
  openssl: MAC ? "brew install openssl" : "sudo apt install openssl",
};

const page = document.getElementById("page");
let status = null; // what the wizard says of this computer
let device = null; // the device being set up
let board = null; // a board or a Shelly that was read and has no folder yet
let chosen = "esp32-ct"; // the type of a device that has no folder yet
let step = 0;
let timers = []; // the polls of this step

// --- Small helpers ---------------------------------------------------------------------------

function h(tag, props, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "class") node.className = value;
    else if (key === "value" || key === "checked" || key === "disabled" || key === "hidden") node[key] = value;
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.flat().filter((child) => child !== null && child !== undefined && child !== false));
  return node;
}

const link = (href, text) => h("a", { href, target: "_blank", rel: "noopener" }, text);
const note = (kind, ...children) => h("div", { class: `note ${kind}` }, ...children);
const button = (text, onclick, props) => h("button", { type: "button", onclick, ...props }, text);

function announce(text) {
  document.getElementById("announce").textContent = text;
}

function memory(key, value) {
  try {
    if (value === undefined) return sessionStorage.getItem(key);
    value === null ? sessionStorage.removeItem(key) : sessionStorage.setItem(key, value);
  } catch { /* a browser without it only forgets the step on a reload */ }
  return null;
}

// The token is taken out of the address bar, so a copied address or a screenshot does not hold it.
const fromAddress = /token=([\w-]+)/.exec(location.hash);
if (fromAddress) {
  memory("token", fromAddress[1]);
  history.replaceState(null, "", location.pathname);
}
const token = fromAddress ? fromAddress[1] : memory("token") || "";

async function api(path, data) {
  let response;
  try {
    response = await fetch("/api/" + path, {
      method: data === undefined ? "GET" : "POST",
      headers: { "X-Wizard-Token": token, ...(data === undefined ? {} : { "Content-Type": "application/json" }) },
      body: data === undefined ? undefined : JSON.stringify(data),
    });
  } catch {
    throw Object.assign(new Error("The wizard does not answer. Is it still running in the terminal?"), { fields: {} });
  }
  const answer = await response.json();
  if (!response.ok) throw Object.assign(new Error(answer.error), { fields: answer.fields || {}, status: response.status });
  return answer;
}

const type = () => (device ? device.type : chosen);
const isShelly = () => type() === "shelly";
const it = () => (isShelly() ? "Shelly" : "board"); // what the texts both types share call the device
const steps = () => STEP_NAMES[type()];
// What FLEX+ shows as L1 to L3: the board's clamps, or the phases of a three-phase Shelly.
const phases = () => (isShelly() ? Array.from({ length: device.shelly.channels }, () => ({ name: "" })) : device.clamps);

const ours = (path, data) => api(`devices/${device.id}${path ? "/" + path : ""}`, data);

// Runs an action of a button: no second click meanwhile, and an error in `place`.
function doing(place, action) {
  return async (event) => {
    const pressed = event.currentTarget;
    pressed.disabled = true;
    place.replaceChildren();
    try {
      await action();
    } catch (error) {
      place.replaceChildren(note("bad", h("p", {}, error.message), ...Object.values(error.fields || {})
        .filter((text) => text !== error.message && text !== "exists").map((text) => h("p", {}, text))));
      announce(error.message);
    }
    pressed.disabled = false;
    if (typeof place.after_ === "function") place.after_();
  };
}

// Calls the function every second, or every pause, until it returns true or the step is left.
function every(action, pause = 1000) {
  const timer = { stopped: false };
  const round = async () => {
    if (timer.stopped) return;
    let done = false;
    try { done = await action(); } catch { /* the next round tries again */ }
    if (!done && !timer.stopped) timer.id = setTimeout(round, pause);
  };
  timers.push(timer);
  round();
}

function copyable(text) {
  const copy = button("Copy", async () => {
    await navigator.clipboard.writeText(text);
    copy.textContent = "Copied";
    setTimeout(() => (copy.textContent = "Copy"), 1500);
  });
  return h("div", { class: "copy" }, h("code", {}, text), copy);
}

// A tag that says how something stands, and a box with the output of a job.
function tag(kind, text) {
  return h("span", { class: `tag ${kind}` }, text);
}

function setTag(node, kind, text) {
  node.className = `tag ${kind}`;
  node.textContent = text;
}

function logBox(label) {
  return h("pre", { class: "log", tabindex: "0", "aria-label": label, hidden: true });
}

// Follows a job into a log box until it ends, then calls done(output).
function follow(job, box, done, progress) {
  let since = 0;
  box.hidden = false;
  box.textContent = "";
  every(async () => {
    const output = await api(`jobs/${job}?since=${since}`);
    since = output.next;
    if (output.lines.length) {
      const atEnd = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
      box.append(output.lines.join("\n") + "\n");
      if (atEnd) box.scrollTop = box.scrollHeight;
    }
    if (progress) progress(output);
    if (output.state === "running") return false;
    await done(output);
    return true;
  });
}

// --- Forms -----------------------------------------------------------------------------------

function field(name, label, input, hint) {
  const id = `f-${name}`;
  input.id = id;
  input.name = name;
  input.setAttribute("aria-describedby", `${id}-hint ${id}-error`);
  return h("div", { class: "field" }, h("label", { for: id }, label), input,
    hint && h("span", { class: "hint", id: `${id}-hint` }, hint), h("span", { class: "error", id: `${id}-error` }));
}

function checkbox(name, label, checked, hint, onchange) {
  return h("label", { class: "check" }, h("input", { type: "checkbox", name, checked, onchange }),
    h("span", {}, h("strong", {}, label), hint && h("span", { class: "hint" }, hint)));
}

const select = (options, value) => h("select", { value }, options.map(([key, text]) =>
  h("option", { value: key, ...(String(key) === String(value) ? { selected: true } : {}) }, text)));

const password = (saved, props) => h("input", {
  type: "password", autocomplete: "new-password", placeholder: saved ? "Saved. Leave empty to keep it" : "", ...props });

function form(submitText, onsubmit, ...children) {
  const problem = h("div", {});
  const main = h("button", { type: "submit", class: "main" }, submitText);
  const node = h("form", { novalidate: true, onsubmit: async (event) => {
    event.preventDefault();
    main.disabled = true;
    problem.replaceChildren();
    for (const error of node.querySelectorAll(".error")) error.textContent = "";
    for (const input of node.querySelectorAll("[aria-invalid]")) input.removeAttribute("aria-invalid");
    try {
      await onsubmit(node);
    } catch (error) {
      let first = null;
      for (const [name, text] of Object.entries(error.fields || {})) {
        const place = document.getElementById(`f-${name}-error`);
        if (!place) continue;
        place.textContent = text;
        const input = document.getElementById(`f-${name}`);
        input.setAttribute("aria-invalid", "true");
        first = first || input;
      }
      problem.replaceChildren(note("bad", h("p", {}, error.message)));
      announce(error.message);
      if (first) first.focus();
    }
    main.disabled = false;
  } }, ...children, problem, h("div", { class: "buttons" }, main));
  return node;
}

const value = (node, name) => node.elements[name] ? node.elements[name].value : "";
const ticked = (node, name) => Boolean(node.elements[name] && node.elements[name].checked);

// --- Moving between the steps ----------------------------------------------------------------

// A program only one type of device needs does not stand in the way of the other.
const toolsFound = (kind = type()) => status.tools.every((tool) => tool.found || (tool.only && tool.only !== kind));

function reachable(number) {
  if (number === 0) return true;
  if (number === 1) return toolsFound("shelly");
  if (!toolsFound()) return false;
  if (number === 2) return true;
  if (!device) return false;
  const done = device.done;
  return [done.board, done.electrical, done.network, done.local || done.bundle || done.connected][number - 3];
}

function stepDone(number) {
  const done = device ? device.done : {};
  return [toolsFound(device ? type() : "shelly"), device, done.board, done.electrical, done.network, done.local, done.connected][number];
}

function paintSteps() {
  document.getElementById("steps").replaceChildren(...steps().map((name, number) => {
    const state = stepDone(number);
    const skipped = state === "skipped";
    return h("li", { class: skipped ? "skipped" : state ? "done" : "", ...(number === step ? { "aria-current": "step" } : {}) },
      h("button", { type: "button", disabled: !reachable(number), onclick: () => go(number) },
        h("span", { class: "dot", "aria-hidden": "true" }, skipped ? "–" : state ? "✓" : number || "•"),
        h("span", {}, name, (state || skipped) && h("span", { class: "hint" }, skipped ? "skipped" : "done"))));
  }));
  document.getElementById("device").textContent = device ? `${device.id}\n${device.folder}` : "";
}

function go(number, focus = true) {
  for (const timer of timers) {
    timer.stopped = true;
    clearTimeout(timer.id);
  }
  timers = [];
  step = reachable(number) ? number : 0;
  memory("step", step);
  memory("device", device ? device.id : null);
  memory("chosen", chosen);
  paintSteps();
  page.replaceChildren(...PAGES[type()][step]().filter(Boolean));
  document.title = `${steps()[step]} · FLEX+ device setup`;
  scrollTo(0, 0);
  if (focus) page.focus();
}

async function refresh() {
  device = await ours();
  paintSteps();
}

const title = (text, ...intro) => [h("h1", {}, text), ...intro.map((part) => h("p", { class: "soft" }, part))];
const next = (text, props) => button(text, () => go(step + 1), { class: "main", ...props });

// --- Start -----------------------------------------------------------------------------------

const missingNow = () => status.tools.filter((tool) => !tool.found);

function start() {
  const missing = missingNow();
  const commands = [...new Set(missing.map((tool) => INSTALL[tool.name]))];
  const again = async () => {
    status = await api("status");
    go(0);
    announce(missingNow().length ? "Something is still missing." : "Every program is there.");
  };
  const problem = h("div", {});
  return [
    ...title("Set up a device for FLEX+", "From a board plugged in over USB, or a Shelly fresh from its box, to a meter that reports to FLEX+, in six steps. " +
      "Everything happens on this computer, and you can stop and carry on later."),
    h("section", {}, h("h2", {}, "Programs the wizard uses"),
      h("ul", { class: "plain" }, status.tools.map((tool) => h("li", {}, tool.found ? tag("good", "Found") : tag("bad", "Missing"),
        " ", h("code", {}, tool.name), tool.name === "esphome" && status.esphome ? ` ${status.esphome}` : "",
        tool.only && h("span", { class: "hint" }, "Only for the ESP32. A Shelly does not need it.")))),
      status.esphome_old && note("warn", h("p", {}, "This ESPHome is older than 2026.3, which the board needs. Update it first.")),
      missing.length > 0 && note("bad", h("p", {}, "Install what is missing, in a terminal:"), commands.map(copyable)),
      missing.length > 0 && h("div", { class: "buttons" }, button("Check again", doing(problem, again), { class: "main" })), problem),
    status.devices.length > 0 && h("section", {}, h("h2", {}, "Carry on with a device"),
      h("ul", { class: "plain" }, status.devices.map((known) => h("li", { class: "choice" },
        h("span", {}, h("strong", {}, known.id), h("span", { class: "hint" }, progress(known.done, known.type))),
        button("Carry on", async () => {
          device = await api(`devices/${known.id}`);
          go([2, 3, 4, 5, 6].find((number) => !stepDone(number)) || 6);
        }, { disabled: !toolsFound(known.type), "aria-label": `Carry on with ${known.id}` }))))),
    h("div", { class: "buttons" }, button("Set up a new device", () => { device = board = null; go(1); },
      { class: "main", disabled: !toolsFound("shelly") })),
    h("p", { class: "soft" }, "Each device gets a folder in ", h("code", {}, status.workspace), ". It holds passwords and the device's private key, so keep it private."),
  ];
}

function progress(done, kind) {
  const name = kind === "shelly" ? "Shelly. " : "ESP32. ";
  if (done.connected) return name + "Connected to FLEX+";
  if (done.bundle) return name + "Has its bundle, not connected yet";
  if (done.local === true) return name + "Passed the local test";
  if (done.network) return name + (kind === "shelly" ? "On the network, not checked yet" : "Configured, not checked yet");
  return name + "Not configured yet";
}

// --- 1 Device type ---------------------------------------------------------------------------

function deviceType() {
  return [
    ...title("Which device is it?"),
    choice("esp32-ct", "ESP32 with CT clamps (ESPHome)", "A board with current clamps, on the phases of one connection or on a circuit each, with or without a relay. Plugged into this computer over USB.",
      !toolsFound("esp32-ct") && "This needs ESPHome, which is not installed. Start shows how to install it."),
    choice("shelly", "Shelly", "A Shelly with a power meter and scripts: a Pro 3EM, a Pro EM-50, a Plus 1PM or a Plus 2PM. " +
      "Fresh from its box or on your network already. No cable: the wizard reaches it over Wi-Fi."),
  ];
}

// One type of device. A device that has its folder is of one type for good.
function choice(kind, heading, text, missing) {
  const other = device && device.type !== kind;
  return h("section", { class: "choice" }, h("div", {}, h("h2", {}, heading), h("p", { class: "soft" }, text),
    missing && h("p", { class: "why" }, missing)),
  !other && button(device ? "Continue" : "Choose", () => {
    if (!device && chosen !== kind) board = null;
    chosen = kind;
    go(2);
  }, { class: "main", disabled: Boolean(missing), "aria-label": `Choose the ${heading}` }));
}

// --- 2 Connect the board ---------------------------------------------------------------------

function boardReview(read) {
  return h("section", {}, h("div", { class: "head" }, h("h2", {}, "Your board"), read.supported
    ? tag("good", "The right chip") : tag("bad", "Another chip")),
  h("dl", {}, [["Port", read.port], ["Chip", read.chip], ["Features", read.features], ["MAC address", read.mac]]
    .flatMap(([name, text]) => [h("dt", {}, name), h("dd", {}, text)])),
  !read.supported && note("bad", h("p", {}, `The configuration is for an ESP32, and this is ${read.family ? `an ${read.family}` : "another chip"}. `,
    "The wizard cannot set it up. Use another board, or follow ", link(MANUAL, "the manual"), " and change the board and the pins yourself.")));
}

function connectBoard() {
  if (device) {
    return [...title("Connect the board", "This device has its folder already. To set up another board, go back to Start."),
      boardReview(device.board), h("dl", {}, h("dt", {}, "Device id"), h("dd", {}, device.id), h("dt", {}, "Folder"), h("dd", {}, device.folder)),
      h("div", { class: "buttons" }, next("Continue"))];
  }
  const place = h("div", {});
  const problem = h("div", {});
  const ports = h("div", {});
  let port = null;
  const read = button("Read board", doing(problem, async () => {
    announce("Reading the board");
    read.textContent = "Reading…";
    try {
      board = await api("board", { port: port ? port.value : null });
    } finally {
      read.textContent = "Read board";
    }
    show();
    announce("The board was read");
  }), { class: "main" });

  function show() {
    if (!board) return;
    place.replaceChildren(boardReview(board), board.supported ? form("Create the device", async (node) => {
      device = await api("devices", { mac: board.mac, id: value(node, "id").trim() });
      status = await api("status");
      go(3);
    }, h("section", {}, field("id", "Device id", h("input", { value: board.device_id, maxlength: 31, spellcheck: "false", autocomplete: "off" }),
      "Up to 31 lowercase letters, digits and hyphens, and no other device may have it. The suggestion is unique for this board."),
    h("p", { class: "soft" }, "You register the board in FLEX+ under exactly this id. It also names the board on your network and in Home Assistant."))) : "");
  }
  show();
  api("ports").then((found) => {
    if (found.ports.length > 1) {
      port = select([["", "Find it for me"], ...found.ports.map((name) => [name, name])], "");
      ports.replaceChildren(field("port", "Port", port, "This computer has several. Choose one if the wrong board is read."));
    }
  }).catch(() => {});
  return [
    ...title("Connect the board"),
    h("section", {}, h("p", {}, "Plug the board in over USB and choose Read board. It is only read, and restarts afterwards."), ports,
      h("div", { class: "buttons" }, read), problem,
      h("details", {}, h("summary", {}, "The board is not found"), h("p", {}, "Try another USB cable, since some only charge. ",
        "Then install the driver for the board's USB chip, CP210x or CH340. Close any other program that uses the port."))),
    place,
  ];
}

// --- 3 Electrical data -----------------------------------------------------------------------

function electricalData() {
  const clamps = h("div", {});
  const most = status.clamp_pins.length;
  const held = device.form === "channels"; // the board reports channels already, so its clamps have their keys
  let chosenForm = held ? "channels" : "phases";
  const count = h("select", {});
  const current = status.clamp_pins.map((_, n) => ({ pin: null, name: "", key: "", ...(device.clamps[n] || {}) }));
  for (const clamp of current) {
    if (clamp.pin === null) clamp.pin = status.clamp_pins.find((pin) => !current.some((other) => other.pin === pin));
  }
  const inputs = current.map((clamp) => ({
    key: held ? clamp.key : "",
    pin: select(status.clamp_pins.map((pin) => [pin, `GPIO${pin}`]), clamp.pin),
    name: h("input", { value: clamp.name, autocomplete: "off" }),
    // Only asked for a clamp that has a key: a new name alone does not say which of the two it is.
    moved: select([["same", "The same circuit as before"], ["moved", "Another circuit than before"]], "same"),
  }));
  const showCount = () => {
    const limit = chosenForm === "channels" ? most : 3;
    const now = Math.min(Number(count.value) || device.clamps.length, limit);
    count.replaceChildren(...Array.from({ length: limit }, (_, n) => h("option", { value: n + 1 }, String(n + 1))));
    count.value = String(now);
  };
  const showClamps = () => {
    const channels = chosenForm === "channels";
    clamps.replaceChildren(...inputs.slice(0, Number(count.value)).map((input, n) => {
      input.name.maxLength = channels ? 32 : 40;
      input.name.placeholder = channels ? "" : `L${n + 1}`;
      return h("fieldset", {}, h("legend", {}, channels ? `Clamp ${n + 1}` + (input.key ? `, channel ${input.key}` : "") : `Clamp ${n + 1}, shown in FLEX+ as L${n + 1}`),
        h("div", { class: "row" }, field(`pin${n + 1}`, "Pin", input.pin),
          channels ? field(`name${n + 1}`, "Circuit", input.name, "The name FLEX+ shows for this channel, for example Heat pump. At most 32 characters.")
            : field(`name${n + 1}`, "Circuit (optional)", input.name, "For example Kitchen")),
        channels && input.key && field(`moved${n + 1}`, "If you change the name: what is this clamp on now?", input.moved,
          "The same circuit keeps its channel and its readings in FLEX+ under the new name. Another circuit gets a new channel, which starts empty and has to be linked to its asset; the old channel keeps the readings it has."));
    }));
  };
  const pick = (value) => { chosenForm = value; showCount(); showClamps(); };
  const option = (value, heading, text) => h("label", { class: "option" },
    h("input", { type: "radio", name: "form", value, checked: chosenForm === value, onchange: () => pick(value) }),
    h("span", {}, h("strong", {}, heading), h("span", { class: "soft" }, text)));
  const formChoice = h("fieldset", { class: "options" }, h("legend", {}, "What are the clamps on?"),
    option("phases", "The phases of one connection", "One to three clamps. FLEX+ shows one meter, with a total and L1 to L3."),
    option("channels", "A circuit each", `One to ${most} clamps. FLEX+ shows each clamp as a channel with its own name, and each can be linked to another asset.`));
  count.addEventListener("change", showClamps);
  showCount();
  showClamps();

  const relayPin = select(status.relay_pins.map((pin) => [pin, `GPIO${pin}`]), device.relay.pin);
  const relay = h("div", { hidden: !device.relay.on },
    field("relay_pin", "Pin of the relay", relayPin, "Only pins that are safe for a relay are listed."),
    checkbox("inverted", "Active low", device.relay.inverted, "For a relay board that switches on when its input is low. After a start the relay has to be off."),
    h("p", { class: "soft" }, "Relay off is normal operation, so wire the contactor so that the load runs while the relay is off. See ",
      link(MANUAL + "#wire-the-relay", "Wire the relay"), "."));
  const wasPhases = !held && device.done.connected;
  return [
    ...title("Electrical data"),
    form("Save and continue", async (node) => {
      device = await ours("electrical", {
        form: chosenForm,
        voltage: Number(value(node, "voltage") || NaN),
        clamps: inputs.slice(0, Number(count.value)).map((input) => ({
          pin: Number(input.pin.value), name: input.name.value, key: input.key, moved: input.moved.value === "moved" })),
        relay: { on: ticked(node, "relay"), pin: Number(relayPin.value), inverted: ticked(node, "inverted") },
      });
      go(4);
    },
    h("section", {}, field("voltage", "Mains voltage (V)", h("input", { type: "number", value: device.voltage, min: 50, max: 500, step: 1 }),
      "230 in most of Europe. A clamp measures current only: the power is that current times this voltage."),
    formChoice, field("clamps", "Number of clamps", count)), clamps,
    wasPhases && note("warn", h("p", {}, "This board reports to FLEX+ as one meter. When you change it to a circuit each, the readings it has in FLEX+ stay with the board, ",
      "every channel starts empty, and the board's asset has to be linked to one of the channels. A relay stays linked as it is. See ",
      link(MANUAL + "#from-phases-to-channels", "From phases to channels"), ".")),
    note("", h("p", {}, "A channel belongs to one circuit for as long as the board lives: the wizard gives each a key (c1, c2 and so on) and never uses a key twice. ",
      "In the phases form the circuit names are for the board's log and Home Assistant only. ",
      "The readings depend on your clamps: see ", link(MANUAL + "#calibrate-the-clamps", "Calibrate the clamps"), ".")),
    h("section", {}, h("h2", {}, "Relay"), checkbox("relay", "The board has a relay that FLEX+ may switch", device.relay.on,
      "The board then is a meter with one switch.", (event) => (relay.hidden = !event.target.checked)), relay)),
  ];
}

// --- 4 Network and passwords -----------------------------------------------------------------

function networkData() {
  const saved = (name) => device.saved.includes(name);
  // A box that shows the part under it while it is ticked, or while it is not.
  function option(name, label, hint, shown, ...parts) {
    const part = h("div", { hidden: device[name] !== shown }, ...parts);
    return [checkbox(name, label, device[name], hint, (event) => (part.hidden = event.target.checked !== shown)), part];
  }
  const key = h("input", { autocomplete: "off", spellcheck: "false", placeholder: saved("api_encryption_key") ? "Saved. Leave empty to keep it" : "" });
  const problem = h("div", {});
  return [
    ...title("Network and passwords", "They are stored in the device's folder on this computer and built into the board's firmware. The page never shows a saved password again."),
    form("Save and continue", async (node) => {
      const data = {};
      for (const name of ["wifi_ssid", "wifi_password", "wifi2_ssid", "wifi2_password", "ap_password", "api_key", "ota_password"]) data[name] = value(node, name);
      for (const name of ["wifi2", "api", "ota", "hotspot_same", "ota_same"]) data[name] = ticked(node, name);
      device = await ours("network", data);
      go(5);
    },
    h("section", {}, h("h2", {}, "Wi-Fi"),
      field("wifi_ssid", "Network name", h("input", { value: device.wifi_ssid, autocomplete: "off", spellcheck: "false" }), "The ESP32 uses 2.4 GHz networks only."),
      field("wifi_password", "Password", password(saved("wifi_password"))),
      ...option("wifi2", "A second network", "The board joins the one it receives best.", true,
        field("wifi2_ssid", "Second network name", h("input", { value: device.wifi2_ssid, autocomplete: "off", spellcheck: "false" })),
        field("wifi2_password", "Second network password", password(saved("wifi2_password"))))),
    h("section", {}, h("h2", {}, "Hotspot"), h("p", { class: "soft" }, "When the board cannot reach its Wi-Fi it opens a hotspot of its own, with a page to pick another network."),
      ...option("hotspot_same", "Use the Wi-Fi password for the hotspot", null, false,
        field("ap_password", "Hotspot password", password(saved("ap_password")), "At least 8 characters"))),
    h("section", {}, h("h2", {}, "Optional"), h("p", { class: "soft" }, "FLEX+ uses neither of these."),
      ...option("api", "Home Assistant", "And the board's log over Wi-Fi.", true,
        field("api_key", "Encryption key", key, "Home Assistant asks for this key when you add the board. You find it later in secrets.yaml."),
        h("div", { class: "buttons" }, button("Generate key", doing(problem, async () => { key.value = (await api("api-key", {})).key; }))), problem),
      ...option("ota", "Updates over Wi-Fi", "New firmware without the USB cable.", true,
        ...option("ota_same", "Use the Wi-Fi password for updates", null, false,
          field("ota_password", "Update password", password(saved("ota_password"))))))),
  ];
}

// --- 2 to 4 for a Shelly ---------------------------------------------------------------------

function shellyReview(read) {
  const one = read.channels === 1;
  const what = read.kind === 1 ? (one ? "1 meter channel" : `${read.channels} meter channels`)
    : one ? "1 switch with a meter" : `${read.channels} switches, each with a meter`;
  const measures = read.kind === null ? "Nothing the scripts can read"
    : read.kind === 0 ? "Three phases, shown in FLEX+ as L1 to L3" : `${what}, ${one ? "a channel" : "each a channel of its own"} in FLEX+`;
  return h("section", {}, h("div", { class: "head" }, h("h2", {}, "Your Shelly"), read.supported ? tag("good", "Can be set up") : tag("bad", "Cannot be set up")),
    h("dl", {}, [["Model", read.model], ["Device id", read.id], ["Firmware", read.firmware], ["Measures", measures],
      ["Switches", read.switches.length ? read.switches.map((id) => `switch ${id}`).join(", ") : "None"],
      ["Reached", read.hotspot ? "On its own hotspot" : `At ${read.host}${read.ssid ? `, on ${read.ssid}` : ""}`]]
      .flatMap(([name, text]) => [h("dt", {}, name), h("dd", {}, text)])),
    read.problem && note("bad", h("p", {}, read.problem)));
}

function findShelly() {
  if (device) {
    return [...title("Find the Shelly", "This Shelly has its folder already. To set up another one, go back to Start."),
      shellyReview(device.shelly), h("dl", {}, h("dt", {}, "Folder"), h("dd", {}, device.folder)),
      h("div", { class: "buttons" }, next("Continue"))];
  }
  const place = h("div", {});
  const problem = h("div", {});
  const looking = h("p", { class: "why" }, "The wizard looks for it every few seconds.");
  let found = false;
  const show = () => {
    if (!board || board.kind === undefined) return;
    found = true;
    looking.hidden = true;
    for (const section of ways) section.hidden = true;
    const creating = h("div", {});
    place.replaceChildren(shellyReview(board), board.supported ? h("section", {},
      h("p", {}, "You register the Shelly in FLEX+ under exactly this id: ", h("strong", {}, board.id), "."),
      h("div", { class: "buttons" }, button("Create the device", doing(creating, async () => {
        device = await api("devices", { shelly: board.id });
        status = await api("status");
        go(3);
      }), { class: "main" }), button("Look for another Shelly", () => { board = null; go(2); })), creating)
      : h("div", { class: "buttons" }, button("Look again", () => { board = null; go(2); }, { class: "main" })));
  };
  const read = async (data) => {
    board = await api("shelly", data);
    show();
    announce("The Shelly was found");
  };
  const known = form("Read this Shelly", async (node) => read({ host: value(node, "host").trim(), password: value(node, "password") }),
    field("host", "Address of the Shelly", h("input", { spellcheck: "false", autocomplete: "off", placeholder: "192.168.1.30" }),
      "Your router lists it, under a name that starts with shelly."),
    field("password", "Its password, if it has one", password(false)));
  const ways = [
    h("section", {}, h("h2", {}, "A Shelly fresh from its box"),
      h("ol", {},
        h("li", {}, "Wire the Shelly and give it power. Have a qualified electrician do the wiring."),
        h("li", {}, "It opens a Wi-Fi hotspot of its own, named after its model, such as ", h("code", {}, "ShellyPlus2PM-A1B2C3D4E5F6"), ", without a password."),
        h("li", {}, "Join that hotspot with this computer, in its Wi-Fi menu. Then come back to this page.")),
      h("p", { class: "soft" }, "This computer has no internet while it is on the hotspot. The wizard keeps working: it runs on this computer."),
      looking, h("div", { class: "buttons" }, button("Look now", doing(problem, () => read({})), { class: "main" })), problem,
      h("details", {}, h("summary", {}, "There is no hotspot"), h("p", {}, "A Shelly that was set up before has its hotspot off. ",
        "If it is on your network, fill in its address below. To start over, hold its reset button for 10 seconds, which puts it back as it left the factory."))),
    h("section", {}, h("h2", {}, "A Shelly that is on your network already"), known),
  ];
  show();
  every(async () => {
    if (!found) await read({});
    return found;
  }, 3000);
  return [...title("Find the Shelly"), ...ways, place];
}

function shellyRelay() {
  const found = device.shelly;
  const switches = found.switches;
  const part = found.kind === 1 ? "Meter channel" : "Switch";
  const names = device.channels.map((channel, n) => field(`name_${n}`, `${part} ${channel.id}`,
    h("input", { type: "text", maxlength: 32, value: channel.name, placeholder: n ? "Boiler" : "Heat pump" })));
  return [
    ...title("Channels and switches"),
    form("Save and continue", async (node) => {
      device = await ours("electrical", { names: device.channels.map((_, n) => node.querySelector(`[name=name_${n}]`).value) });
      go(4);
    },
    h("section", {}, h("h2", {}, "What it measures"),
      ...(found.kind === 0 ? [h("p", {}, "The three phases of one connection, shown in FLEX+ as L1, L2 and L3 with their total."),
        h("p", { class: "soft" }, "The script finds this out by itself each time it starts. There is nothing to set.")]
        : [h("p", {}, `${found.kind === 1 ? "Each meter channel" : "Each switch"} measures a circuit of its own, so FLEX+ gets each as a channel that can be the meter of its own asset. Nothing is added up. Say what each one measures:`),
          ...names,
          h("p", { class: "soft" }, "The Shelly keeps these names and tells them to FLEX+, which shows them as they are. To change one later, come back here.")])),
    h("section", {}, h("h2", {}, switches.length === 1 ? "Switch" : "Switches"), switches.length
      ? h("p", {}, `FLEX+ can switch ${switches.length === 1 ? `switch ${switches[0]}` : `any of switches ${switches.join(", ")}`} of this Shelly. You choose that in FLEX+, when you link a switch to an asset, and not here.`)
      : h("p", { class: "soft" }, "This Shelly has no switch. A Pro 3EM gets one with its Switch add-on, which has to be enabled first: see ",
        link(SHELLY_MANUAL + "#4-enable-the-switch-add-on", "Enable the Switch add-on"), ". Then start again with this Shelly."),
      switches.length > 0 && (device.relay.off_reduces
        ? note("warn", h("p", {}, "A switch of this Shelly carries the load it measures. In normal operation it is on, and FLEX+ switches it off to reduce. FLEX+ steers one switch of a device for now."))
        : h("p", { class: "soft" }, "Relay off is normal operation, so wire the contactor so that the load runs while the relay is off. See ",
          link(SHELLY_MANUAL + "#1-wire-the-meter", "Wire the meter"), ".")))),
  ];
}

function shellyNetwork() {
  const saved = (name) => device.saved.includes(name);
  const onHotspot = device.host === "192.168.33.1";
  const names = h("datalist", { id: "networks" });
  const log = logBox("What the wizard does on the Shelly");
  const problem = h("div", {});
  const state = h("p", { class: "why" });
  const forward = h("div", { class: "buttons", hidden: !device.done.network }, next("Continue"));
  const watch = (job) => follow(job, log, async (output) => {
    await refresh();
    state.textContent = "";
    if (output.state === "ok") {
      announce("The Shelly is on the network");
      go(5);
    } else if (output.state === "failed") {
      problem.replaceChildren(note("bad", h("p", {}, `This failed: ${output.step}. The last line of the log says why.`)));
      announce("Failed");
    }
  }, (output) => { if (output.state === "running") state.textContent = `${output.step || "Starting"}…`; });
  ours("networks", {}).then((found) => names.replaceChildren(...found.networks.map((name) => h("option", { value: name })))).catch(() => {});
  if (device.job) api(`jobs/${device.job}`).then((output) => { if (output.state === "running") watch(device.job); }).catch(() => {});
  return [
    ...title("Network and password", "They are stored in the device's folder on this computer. The page never shows a saved password again."),
    device.done.network && note("good", h("p", {}, `The Shelly is on the network, at ${device.host}. Save again only to change something.`)),
    form("Save and continue", async (node) => {
      problem.replaceChildren();
      device = await ours("network", { wifi_ssid: value(node, "wifi_ssid").trim(), wifi_password: value(node, "wifi_password"), password: value(node, "password") });
      watch(device.job);
    },
    h("section", {}, h("h2", {}, "Wi-Fi"),
      field("wifi_ssid", "Network name", h("input", { value: device.wifi_ssid, autocomplete: "off", spellcheck: "false", list: "networks" }),
        onHotspot ? "The networks the Shelly sees are suggested. It uses 2.4 GHz networks only, and the network needs the internet."
          : "The Shelly is on a network already. Leave this empty to keep it."), names,
      field("wifi_password", "Wi-Fi password", password(saved("wifi_password")))),
    h("section", {}, h("h2", {}, "The Shelly's own password"),
      field("password", device.shelly.auth ? "The password this Shelly has" : "Password of the Shelly (optional)", password(saved("password")),
        device.shelly.auth ? "The wizard needs it to change the Shelly, and does not change the password itself."
          : "For the Shelly's own page, with the user admin. You may leave it empty: then anyone on the network can change the Shelly and read its key. Store a password in a password manager."))),
    h("section", {}, h("h2", {}, "What happens when you save"),
      h("ol", {},
        h("li", {}, "The Shelly joins this network, and gets its password if you gave one."),
        h("li", {}, "Shelly Cloud, Bluetooth and the Shelly's hotspot are switched off."),
        onHotspot && h("li", {}, "With the hotspot gone, this computer goes back to its own network by itself. If it does not, choose your network in its Wi-Fi menu."),
        h("li", {}, "The wizard finds the Shelly on the network, and updates its firmware when it is too old for the scripts.")),
      state, problem, log),
    forward,
  ];
}

// Where the Shelly answers: looked for every few seconds while the step is open, and an address to
// fill in when the network gave it another one.
function hostChoice(changed) {
  const address = h("input", { value: device.host, spellcheck: "false", autocomplete: "off" });
  const state = tag("", "Looking…");
  const problem = h("div", {});
  const look = async (typed) => {
    const answer = await ours("host", typed ? { host: typed } : {});
    const moved = answer.host !== device.host;
    device = { ...device, host: answer.host };
    if (moved || typed) address.value = answer.host;
    setTag(state, answer.reachable ? "good" : "bad", answer.reachable ? "Answers" : "Does not answer");
    if (changed) changed();
  };
  const again = button("↻ Look again", doing(problem, () => look(address.value.trim() === device.host ? "" : address.value.trim())),
    { class: "small", "aria-label": "Look for the Shelly again" });
  const box = field("host", "Address of the Shelly", address, "Found by the wizard. Fill in another one if the network gave the Shelly a new address.");
  const label = box.firstChild;
  const head = h("div", { class: "head" });
  box.insertBefore(head, label);
  head.append(label, state, again);
  every(async () => { if (document.activeElement !== address) await look(""); return false; }, 5000);
  return h("div", {}, box, problem);
}

// --- 5 Check ---------------------------------------------------------------------------------

// Whether the board is flashed over Wi-Fi, to its name on the network, and not over a USB port.
const overWifi = () => Boolean(device.wifi_port) && device.port === device.wifi_port;

// The port the board is on: whether it is plugged in now, and a choice when it moved or there are
// several. A board that takes updates over Wi-Fi has its name on the network as one more choice. It is looked for again every few seconds while the step is open, or at once with the button.
function portChoice(changed) {
  const place = h("div", {});
  let ports = null;
  let drawn = "";
  const draw = () => {
    const wifi = overWifi();
    const there = wifi || ports.includes(device.port);
    const options = ports.map((name) => [name, name]);
    if (device.wifi_port) options.push([device.wifi_port, `Over Wi-Fi (${device.wifi_port})`]);
    if (!there) options.unshift([device.port, device.port]);
    const choice = select(options, device.port);
    const problem = h("div", {});
    choice.addEventListener("change", async () => {
      try {
        device = await ours("port", { port: choice.value });
        problem.replaceChildren();
        show();
        if (changed) changed();
      } catch (error) { problem.replaceChildren(note("bad", h("p", {}, error.message))); }
    });
    const again = button("↻ Look again", async () => {
      if (await look()) return;
      again.textContent = there ? "Still plugged in" : "Not found yet";
      setTimeout(() => (again.textContent = "↻ Look again"), 1500);
    }, { class: "small", "aria-label": "Look for the board again" });
    const hint = wifi ? "The board has to be on, and on the same network as this computer. Its firmware has to be one flashed with Updates over Wi-Fi."
      : !there ? "Plug the board in over USB. The wizard looks for it every few seconds."
      : ports.length > 1 ? "This computer has several ports. Choose the one the board is on." : null;
    const box = field("port", "Port of the board", choice, hint);
    const label = box.firstChild;
    const head = h("div", { class: "head" });
    box.insertBefore(head, label);
    head.append(label, wifi ? tag("", "Over Wi-Fi") : there ? tag("good", "Plugged in") : tag("bad", "Not plugged in"), again);
    place.replaceChildren(box, problem);
  };
  // Draws again only when something changed, so a choice being made is not taken away.
  const show = () => {
    const now = JSON.stringify([ports, device.port, device.wifi_port]);
    if (now === drawn) return false;
    const before = drawn && JSON.parse(drawn);
    drawn = now;
    draw();
    if (before && !overWifi()) announce(ports.includes(device.port) ? "The board is plugged in" : "The board is not plugged in");
    return true;
  };
  const look = async () => {
    ports = (await api("ports")).ports;
    return show();
  };
  every(async () => { await look(); return false; }, 3000);
  return place;
}

function check() {
  const shelly = isShelly();
  const parts = {};
  const section = (name, heading, ...children) => {
    parts[name] = { tag: tag("", ""), problem: h("div", {}) };
    parts[name].problem.after_ = () => paint();
    return h("section", {}, h("div", { class: "head" }, h("h2", {}, heading), parts[name].tag), ...children, parts[name].problem);
  };
  let running = null; // the name of the part whose job runs
  let runningStep = "";
  let test = device.test;

  // 5.1 and 5.3: jobs on the board's configuration
  const configLog = logBox("Output of the configuration check");
  const flashLog = logBox("Build log");
  const boardLog = logBox("Log of the board");
  const boxes = { config: configLog, flash: flashLog, log: boardLog };
  let job = null;

  function begin(name, id) {
    running = name;
    job = id;
    paint();
    follow(id, boxes[name], async (output) => {
      running = job = null;
      await refresh();
      if (output.state === "failed") parts[name === "log" ? "flash" : name].problem.replaceChildren(note("bad", h("p", {}, {
        config: "ESPHome does not accept the configuration. The output says what is wrong.",
        flash: shelly ? `This failed: ${output.step}. The last line of the log says why.`
          : output.step.startsWith("Build") ? "The build failed. The end of the log says why. The first build needs the internet."
            : overWifi() ? "The board was not flashed. Is it on, and on the same network as this computer? If it stays out of reach, plug it in and choose its USB port."
              : "The board was not flashed. Check the cable, and that no other program uses the port.",
        log: overWifi() ? "The log stopped. Is the board on, and on the same network as this computer?" : "The log stopped. Check the cable, and that no other program uses the port.",
      }[name])));
      announce({ ok: "Done", failed: "Failed", stopped: "Stopped" }[output.state]);
      paint();
    }, (output) => { runningStep = output.step; paint(); });
  }
  const act = (name, path) => doing({ replaceChildren: (...nodes) => parts[name === "log" ? "flash" : name].problem.replaceChildren(...nodes), after_: () => paint() },
    async () => begin(name, (await ours(path, {})).job));

  const configButton = button("Check the configuration", act("config", "config"), { class: "main" });
  const flashButton = button(shelly ? "Set up the Shelly" : "Flash the board", act("flash", shelly ? "setup" : "flash"), { class: "main" });
  const flashWhy = h("p", { class: "why" }, shelly ? "Start the broker first: the Shelly is told its address." : "Start the broker first: its address is built into the firmware.");
  const logButton = button("Show the board's log", act("log", "log"));
  const stopButton = button("Stop", async () => { if (job) await api(`jobs/${job}/stop`, {}); });

  // 5.2 the broker
  const address = h("input", { value: device.address, spellcheck: "false", autocomplete: "off" });
  const brokerForm = form("Start the broker", async () => {
    device = await ours("broker-start", { address: address.value.trim() });
    test = device.test;
    paint();
    paintSteps();
    listen();
  }, field("address", "Address of this computer", address, `Found on this computer. The ${it()} connects to it, so both have to be on the same network.`));
  const brokerStop = button("Stop the broker", async () => { device = await ours("broker-stop", {}); test = device.test; paint(); });

  // 5.4 the messages
  const rows = h("tbody", {});
  const messages = h("div", { class: "messages", tabindex: "0", "aria-label": "Messages" }, h("table", {},
    h("thead", {}, h("tr", {}, h("th", { scope: "col", class: "time" }, "Time"), h("th", { scope: "col", class: "topic" }, "Topic"), h("th", { scope: "col" }, "Message"))), rows));
  let listening = false;
  function listen() {
    if (listening) return;
    listening = true;
    let since = 0;
    rows.replaceChildren();
    every(async () => {
      const output = await ours(`messages?since=${since}`);
      if (output.next < since) rows.replaceChildren();
      since = output.next;
      const atEnd = messages.scrollHeight - messages.scrollTop - messages.clientHeight < 40;
      rows.append(...output.messages.map((message) => h("tr", { class: message.problems.length ? "wrong" : message.from === "wizard" ? "sent" : "" },
        h("td", {}, message.time), h("td", { class: "mono" }, message.topic, message.from === "wizard" && h("span", { class: "hint" }, "sent by the wizard")),
        h("td", { class: "mono" }, message.payload, message.problems.map((text) => h("span", { class: "error" }, text))))));
      if (atEnd) messages.scrollTop = messages.scrollHeight;
      const passed = test && test.passed;
      test = output.test;
      if (test && test.passed && !passed) { await refresh(); announce("The local test passed"); }
      paint();
      listening = Boolean(test && test.running);
      return !listening;
    });
  }

  // 5.5 FLEX+'s part
  const live = h("div", { class: "live", hidden: true });
  const reportList = h("ul", { class: "plain" });
  const liveList = h("ul", { class: "plain" });
  const relayList = h("ul", { class: "plain" });
  const askProblem = h("div", {});
  askProblem.after_ = () => paint();
  // A Shelly with several switches: the one the relay test uses. FLEX+ makes its own choice later.
  const testSwitch = shelly && device.shelly.switches.length > 1 && select(device.shelly.switches.map((id) => [id, `Switch ${id}`]), device.relay.id);
  const ask = (name) => doing(askProblem, async () => {
    test = await ours("command", { name, ...(testSwitch ? { switch: Number(testSwitch.value) } : {}) });
    paint();
  });
  const intro = [
    ...title("Check", `The ${it()} first talks to a broker on this computer, where the wizard plays FLEX+'s part. No FLEX+ account is needed yet.`),
    device.connection === "flexplus" && note("warn", h("p", {}, `This ${it()} is set for FLEX+. ${shelly ? "Setting it up" : "Checking or flashing"} here sets it back to the broker on this computer. Connect it again in step 6 afterwards.`)),
  ];
  const pointer = note("", h("p", {}));
  // A Shelly has no configuration to check, so its parts are numbered from the broker on.
  const first = shelly ? 0 : 1;
  const brokerSection = section("broker", `${first + 1}. Start the local broker`, brokerForm, h("div", { class: "buttons" }, brokerStop),
    h("p", { class: "soft" }, "It has no password, so use it on a network you trust. If the computer asks whether mosquitto may accept connections, allow it."));
  const sections = shelly ? [
    brokerSection,
    section("flash", "2. Set up the Shelly", hostChoice(),
      h("p", { class: "soft" }, "Names the channels, installs the two FLEX+ scripts, points the Shelly at the broker on this computer and restarts it. This takes about a minute."),
      h("div", { class: "buttons" }, flashButton, stopButton), flashWhy, flashLog),
  ] : [
    section("config", "1. Check the configuration", h("div", { class: "buttons" }, configButton), configLog),
    brokerSection,
    section("flash", "3. Flash the board", portChoice(() => paint()), h("p", { class: "soft" }, "The first build takes several minutes."),
      h("div", { class: "buttons" }, flashButton, logButton, stopButton), flashWhy, flashLog, boardLog),
  ];
  sections.push(section("messages", `${first + 3}. What the ${it()} says`, h("p", { class: "soft" }, "Every message on the broker shows up here, checked against the basics of the profile."), messages, pointer));
  const reducing = device.relay.off_reduces ? "off" : "on"; // what the relay does for a reduction
  const releasing = device.relay.off_reduces ? "on" : "off";
  const asks = {
    interval: button("Send interval", ask("interval"), { class: "main" }), live: button("Ask for the live view", ask("live"), { class: "main" }),
    rules: button("Send rules", ask("rules")), reduce: button("Reduce for 60 s", ask("reduce")), release: button("Release", ask("release")),
  };
  const subtest = (heading, ...children) => h("div", { class: "subtest" }, h("h3", {}, heading), ...children);
  sections.push(section("play", `${first + 4}. Play FLEX+'s part`, askProblem,
    subtest("Test 1: the reports", h("div", { class: "buttons" }, asks.interval), reportList),
    subtest("Test 2: the live view", h("div", { class: "buttons" }, asks.live), liveList, live),
    subtest("Test 3: the relay", device.relay.on
      ? note("warn", h("p", {}, "These really switch the relay. Disconnect the contactor, or use a load that may go off."))
      : h("p", { class: "soft" }, shelly ? "Nothing to test: this Shelly has no switch." : "Nothing to test: FLEX+ switches no relay of this board. You can add one in step 3."),
    device.relay.on && testSwitch && field("switch", "Switch to test", testSwitch, "Send rules again after choosing another one. In FLEX+ you choose the switch anew."),
    device.relay.on && h("div", { class: "buttons" }, asks.rules, asks.reduce, asks.release), relayList)));

  // A line of the checklist: ticked, crossed when the board refused or is late, or open with what to wait for.
  const NO_ANSWER = shelly ? "The Shelly did not answer. Is it still connected? Choose Set up the Shelly again in part 2."
    : "The board did not answer. Is it still connected? Choose \"Show the board's log\" in part 3: it has to say \"Connected\" after [mqtt].";
  const NO_INFO = "No info message followed the answer. FLEX+ learns the channels from it, and the one after this answer is the only one it is sure to get: " +
    (shelly ? "set up the Shelly again in part 2, so that it runs the current script." : "flash the board again in part 3, so that it runs the current firmware.");
  function item(ok, text, name, waiting) {
    const refused = !ok && answerOf(name);
    const late = !ok && test && test.late.includes(name);
    const why = refused || (late && (name === "reports" ? lateReports() : name === "info" ? NO_INFO : NO_ANSWER));
    const state = ok ? "ticked" : why ? "crossed" : "";
    return h("li", { class: `item ${state}` },
      h("span", { class: "box", role: "img", "aria-label": { ticked: "Done", crossed: "Failed" }[state] || "Not done yet" }, { ticked: "✓", crossed: "✕" }[state] || ""),
      h("span", {}, text, why ? h("span", { class: "error" }, why) : !ok && waiting && h("span", { class: "hint" }, waiting)));
  }
  const lateReports = () => (test.reports ? "The second report is late. " : "No report came. ") + (test.clock === false
    ? `The ${it()}'s clock is not set, and it sends no readings without it. It needs a time server, so a network with internet.`
    : shelly ? "Is the Shelly still connected? Choose Set up the Shelly again in part 2, then Send interval again."
      : "Is the board still connected? Choose \"Show the board's log\" in part 3, then Send interval again.");
  const REASONS = {
    min_gap: "min_gap: the rules ask for 5 minutes between two reductions", no_heartbeat: "no_heartbeat: the board heard no heartbeat lately",
    time_not_synced: "time_not_synced: the board's clock is not set yet. It needs a time server, so a network with internet",
    no_rules: "no_rules: send the rules first",
    rules_above_ceiling: shelly ? "rules_above_ceiling: the Shelly has no such switch" : "rules_above_ceiling: was the board flashed after the relay was added?",
  };
  const answerOf = (name) => test && test.answers[name] ? REASONS[test.answers[name]] || test.answers[name] : null;

  const forward = button("Continue", async () => {
    if (!device.done.local) device = await ours("skip", {});
    go(6);
  }, { class: "main" });
  const forwardWhy = h("p", { class: "why" });

  function paint() {
    const done = device.done;
    const busy = Boolean(running && running !== "log");
    const on = Boolean(test && test.running);
    const result = (name, ok, waiting) => setTag(parts[name].tag, ok === true ? "good" : ok === false ? "bad" : "", ok === true ? "Done" : ok === false ? "Failed" : waiting);
    if (shelly) { /* no configuration to check */ } else if (running === "config") setTag(parts.config.tag, "busy", "Checking…");
    else result("config", done.config, "Not checked yet");
    if (busy && running === "flash") setTag(parts.flash.tag, "busy", `${runningStep || "Starting"}…`);
    else result("flash", done.flash, shelly ? "Not set up yet" : "Not flashed yet");
    setTag(parts.broker.tag, on ? "good" : "", on ? "Running" : "Not running");
    if (!on) setTag(parts.messages.tag, "", "Needs the broker");
    else if (!test.heard) setTag(parts.messages.tag, "busy", `Waiting for the ${it()}…`);
    else setTag(parts.messages.tag, test.problems ? "bad" : "good", test.problems ? `${test.problems} with a problem` : "All in order");
    setTag(parts.play.tag, done.local === true ? "good" : "", done.local === true ? "Passed" : "Not passed yet");

    configButton.disabled = busy;
    flashButton.disabled = busy || !on;
    flashWhy.hidden = on;
    logButton.disabled = busy || running === "log" || !done.flash;
    stopButton.hidden = !running;
    brokerForm.hidden = on;
    brokerStop.parentNode.hidden = !on;
    for (const [name, node] of Object.entries(asks)) {
      const relay = !["interval", "live"].includes(name);
      node.disabled = !on || (relay && !device.relay.on) || (["reduce", "release"].includes(name) && test.answers.rules !== "rules");
    }
    const seen = test || { answers: {}, reports: 0 };
    reportList.replaceChildren(
      item(seen.interval, `The ${it()} confirms the interval`, "interval"),
      seen.info && seen.info.wanted && item(seen.info.after_interval, `The ${it()} names its channels in an info message right after that`, "info"),
      item(seen.reports >= 2 && seen.power, `Two reports arrive by themselves after that (${Math.min(seen.reports, 2)} of 2)`, "reports",
        seen.interval && (seen.reports ? "Wait 1 minute for the second report" : "Wait up to 1 minute for the first report")));
    liveList.replaceChildren(
      item(seen.live, "The live view arrives", "live"));
    relayList.replaceChildren(...(device.relay.on ? [
      item(seen.answers.rules === "rules", `The ${it()} stores the rules`, "rules"),
      item(seen.answers.reduce === "reduce", `The ${it()} accepts the reduction, and the relay turns ${reducing}`, "reduce"),
      item(seen.answers.release === "release", `The ${it()} confirms the release, and the relay turns ${releasing}`, "release"),
      seen.answers.rules && h("li", {}, tag(seen.reduced ? "busy" : "", `The relay is ${seen.reduced ? reducing : releasing} now`)),
    ].filter(Boolean) : []));
    pointer.hidden = !on || !test.heard || test.interval;
    pointer.firstChild.textContent = `The ${it()} is connected, and waits to hear how often to report. It sends no readings until then: go on to part ${first + 4} and choose Send interval.`;
    if (test) {
      live.hidden = !test.live;
      if (test.live) {
        const box = (name, watts, amps) => h("div", {}, name, h("strong", {}, `${watts} W`), amps === undefined ? "" : `${amps} A`);
        if (device.channels.length) {
          live.replaceChildren(...device.channels.map((channel) => test.live[`power_w_${channel.key}`] === undefined
            ? h("div", {}, channel.name, h("strong", {}, "No reading"))
            : box(`${channel.name} (${channel.key})`, test.live[`power_w_${channel.key}`], test.live[`current_a_${channel.key}`])));
        } else live.replaceChildren(box("Total", test.live.power_w), ...phases().map((clamp, n) =>
          test.live[`power_w_l${n + 1}`] === undefined ? h("div", {}, clamp.name || `L${n + 1}`, h("strong", {}, "No reading"))
            : box(clamp.name ? `${clamp.name} (L${n + 1})` : `L${n + 1}`, test.live[`power_w_l${n + 1}`], test.live[`current_a_l${n + 1}`])));
      }
    }
    forward.textContent = done.local ? "Continue" : "Continue anyway";
    forward.disabled = busy;
    forwardWhy.textContent = done.local === true ? `The ${it()} does what FLEX+ expects of it.` : "The test is not passed yet. A mistake is easier to find here than at FLEX+.";
  }
  paint();
  if (test && test.running) listen();
  if (device.job) {
    api(`jobs/${device.job}`).then((output) => {
      const name = { "Check the configuration": "config", "Flash the board": "flash", "The board's log": "log", "Set up the Shelly": "flash" }[output.name];
      if (name && output.state === "running") begin(name, device.job);
    }).catch(() => {});
  }
  return [...intro, ...sections, h("div", { class: "buttons" }, forward), forwardWhy];
}

// --- 6 Connect to FLEX+ ----------------------------------------------------------------------

function connectFlexplus() {
  const shelly = isShelly();
  const done = device.done;
  const again = async () => { await refresh(); go(6, false); };

  // The key and the request
  const keyProblem = h("div", {});
  const makeKey = (fresh) => async () => {
    try {
      device = await ours("key", { again: fresh });
    } catch (error) {
      if (error.fields.key !== "exists" || !confirm(`${error.message} Make another key and lose it?`)) throw error;
      device = await ours("key", { again: true });
    }
    go(6, false);
    announce("The signing request is ready");
  };
  const request = () => {
    const box = h("textarea", { readonly: true, "aria-label": "Signing request", spellcheck: "false" }, device.csr);
    const copy = button("Copy the request", async () => { await navigator.clipboard.writeText(device.csr); copy.textContent = "Copied"; }, { class: "main" });
    return [box, h("div", { class: "buttons" }, copy, button("Download device.csr", () => {
      const url = URL.createObjectURL(new Blob([device.csr], { type: "application/pkcs10" }));
      h("a", { href: url, download: "device.csr" }).click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    }), button("Make another key", doing(keyProblem, async () => {
      if (confirm("A certificate issued for the old key stops working with the new one. Make another key?")) await makeKey(true)();
    })))];
  };
  // Where the key is made: here, so it never leaves this computer, or in FLEX+, which gives it once in the bundle.
  // Remembered for this device until the page is closed; otherwise worked out from what is in its folder.
  const generated = done.bundle && !device.csr;
  const where = memory(`key-${device.id}`) || (generated ? "flexplus" : "here");
  const here = where === "here";
  const pick = (value) => {
    memory(`key-${device.id}`, value);
    go(6, false);
    document.querySelector("input[name=key-where]:checked").focus();  // the page was drawn again
  };
  const option = (value, title, text) => h("label", { class: "option" },
    h("input", { type: "radio", name: "key-where", value, checked: where === value, onchange: () => pick(value) }),
    h("span", {}, h("strong", {}, title), h("span", { class: "soft" }, text)));
  const keyChoice = h("fieldset", { class: "options" }, h("legend", {}, `Where is the ${it()}'s private key made?`),
    option("here", "On this computer (recommended)", "The key never leaves this computer. FLEX+ gets a signing request and signs it."),
    option("flexplus", "In FLEX+", "FLEX+ makes the key and gives it to you once, with the other files."));
  const fields = [["Device kind", "FLEX+ MQTT device"], ["Device id", device.id], ["Display name", "The name people see in FLEX+"],
    ["Reporting interval", "Five minutes, unless you need another"],
    ["Device key", here ? "Certificate signing request. Paste the request above." : "Generate a key in FLEX+"]];
  const keyTag = here ? (device.csr ? tag("good", "Key made") : tag("", "Not made yet"))
    : generated ? tag("good", "Key from FLEX+") : tag("", "Not registered yet");
  const keySection = h("section", {}, h("div", { class: "head" }, h("h2", {}, here ? `1. Make the key and register the ${it()}` : `1. Register the ${it()}`), keyTag),
    here && h("p", {}, "The private key is made on this computer and stays here. FLEX+ gets a signing request only."),
    here && (device.csr ? request() : h("div", { class: "buttons" }, button("Make the key and the request", doing(keyProblem, makeKey(false)), { class: "main" }))),
    here && keyProblem,
    !here && device.csr && note("warn", h("p", {}, "A key was made on this computer before. It is replaced by the private-key.pem that FLEX+ gives you.")),
    h("p", {}, "In FLEX+, open the project's ", h("strong", {}, "Devices"), " page and choose ", h("strong", {}, "Add device"), ". Enter:"),
    h("dl", {}, fields.flatMap(([name, text]) => [h("dt", {}, name), h("dd", {}, text)])),
    h("p", {}, here ? "When you add the device, FLEX+ signs the request and offers the bundle to download, as separate files or with "
      : "When you add the device, FLEX+ offers the bundle to download. It shows the private key only this once, so download it before you close the dialog, on its own or with ",
      h("strong", {}, "Download all as ZIP"), "."),
    h("p", {}, "The device kinds are offered to owners of the workspace. Adding the device links it to no asset yet and raises no alarm: ",
      "the alarm for a silent device starts when you link it to an asset, after part 4. ", link(DOCS + "docs/register-in-flexplus.md", "Register in FLEX+"), " has the details."),
    h("p", { class: "soft" }, "Is the device in FLEX+ already, and was its identity revoked or its key lost? Add nothing new: open the device on the Devices page, choose ",
      h("strong", {}, "Issue identity"), ", and add the new bundle in part 2. The device id stays the same."));

  // The bundle
  const bundleProblem = h("div", {});
  const send = async (files) => {
    bundleProblem.replaceChildren();
    try {
      device = await ours("bundle", { files });
      go(6, false);
      announce("The bundle is right");
    } catch (error) {
      bundleProblem.replaceChildren(note("bad", h("p", {}, error.message)));
      announce(error.message);
    }
  };
  const read = (file) => new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve({ name: file.name, data: reader.result.slice(reader.result.indexOf(",") + 1) });
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
  const take = async (list) => {
    const files = [...list];
    if (!files.length) return;
    if (files.reduce((sum, file) => sum + file.size, 0) > 2 * 1024 * 1024) {
      bundleProblem.replaceChildren(note("bad", h("p", {}, "These files are far too large to be FLEX+'s bundle.")));
      return;
    }
    await send(await Promise.all(files.map(read)));
  };
  const picker = h("input", { type: "file", multiple: true, id: "files", onchange: () => take(picker.files) });
  const drop = h("div", { class: "drop",
    ondragover: (event) => { event.preventDefault(); drop.classList.add("over"); },
    ondragleave: () => drop.classList.remove("over"),
    ondrop: (event) => { event.preventDefault(); drop.classList.remove("over"); take(event.dataTransfer.files); },
  }, h("label", { for: "files" }, "Drop the ZIP or the files here, or choose them"), picker,
  h("span", { class: "hint" }, here ? "The ZIP, or certificate.pem, AmazonRootCA1.pem and thing.json. Choose them all at once."
    : "The ZIP, or certificate.pem, AmazonRootCA1.pem, thing.json and private-key.pem. Choose them all at once."));
  const demoButton = (text, kind) => button(text, async () => send((await ours("demo-bundle", { kind: !here && kind === "good" ? "flexplus" : kind })).files));
  const bundleSection = h("section", {}, h("div", { class: "head" }, h("h2", {}, "2. Add the bundle"), done.bundle ? tag("good", "Checked and stored") : tag("", "Not added yet")),
    h("p", {}, `After you download the bundle from FLEX+, add it here. The wizard checks that it is for this ${it()}`,
      here ? " and this key" : "", ", then keeps it in the device's folder."),
    device.identity && h("dl", {}, [["Device id", device.identity.thing_name], ["Endpoint", device.identity.endpoint], ["Environment", device.identity.environment],
      ["Certificate id", device.identity.certificate_id]].filter(([, text]) => text).flatMap(([name, text]) => [h("dt", {}, name), h("dd", {}, text)])),
    drop, status.demo && h("div", { class: "buttons" }, demoButton("Demo: a right bundle", "good"), demoButton("Demo: for another device", "name"), here && demoButton("Demo: for another key", "key")),
    bundleProblem);

  // The try
  const tryProblem = h("div", {});
  const tryLog = logBox("Output of the try");
  const tryTag = done.tried ? tag("good", "Works") : done.tried === false ? tag("bad", "Failed") : tag("", "Not tried yet");
  const result = device.try;
  const tryButton = button("Try it from this computer", doing(tryProblem, async () => {
    setTag(tryTag, "busy", "Connecting…");
    const { job } = await ours("try", {});
    await new Promise((resolve) => follow(job, tryLog, resolve));
    await again();
    announce(device.try ? device.try.message : "");
  }), { class: done.tried ? "" : "main", disabled: !done.bundle });
  const trySection = h("section", {}, h("div", { class: "head" }, h("h2", {}, "3. Try it from this computer"), tryTag),
    h("p", { class: "soft" }, `Connects once with the bundle, for a few seconds. If the ${it()} is connected to FLEX+ already, the broker cuts it off for that moment.`),
    h("div", { class: "buttons" }, tryButton), tryProblem, result && note(result.ok ? "good" : "bad", h("p", {}, result.message)), tryLog);

  // The board
  const connectProblem = h("div", {});
  const connectLog = logBox(shelly ? "What the wizard does on the Shelly" : "Build log and log of the board");
  const connectTag = done.connected ? tag("good", "Connected") : tag("", "Not connected yet");
  const waiting = h("p", { class: "why" });
  let job = null;
  const stop = button("Stop", () => job && api(`jobs/${job}/stop`, {}), { hidden: true });
  const followConnect = (id) => {
    job = id;
    stop.hidden = false;
    connectButton.disabled = tryButton.disabled = true;
    let logSince = 0;
    follow(id, connectLog, async (output) => {
      stop.hidden = true;
      await refresh();
      if (output.state === "ok") {
        go(6, false);
        announce(!shelly && overWifi() ? "The board is flashed. See in FLEX+ that it comes back online" : `The ${it()} is connected to FLEX+`);
        return;
      }
      connectButton.disabled = tryButton.disabled = false;
      waiting.textContent = "";
      setTag(connectTag, output.state === "failed" ? "bad" : "", output.state === "failed" ? "Failed" : "Stopped");
      if (output.state === "failed") connectProblem.replaceChildren(note("bad", h("p", {}, `This failed: ${output.step}. The end of the log says why.` +
        (!shelly && overWifi() && output.step.startsWith("Flash") ? " Is the board on, and on the same network as this computer? If it stays out of reach, plug it in and choose its USB port." : ""))));
    }, (output) => {
      if (output.state === "running") setTag(connectTag, "busy", `${output.step || "Starting"}…`);
      if (output.step.startsWith(shelly ? "Wait" : "Read")) {
        logSince = logSince || Date.now();
        waiting.textContent = Date.now() - logSince < 90000 ? `Waiting for the ${it()} to ${shelly ? "connect to FLEX+" : "tell FLEX+ how it started"}. This takes up to a minute.`
          : shelly ? "The Shelly has not reached FLEX+ yet. Does part 3 here work? Does the Shelly's network allow port 8883?"
            : "The board has not reached FLEX+ yet. Lines with [mqtt] or [wifi] in the log say why. Does step 3 here work? Does the board's network allow port 8883?";
      }
    });
  };
  const connectButton = button(`Connect the ${it()}`, doing(connectProblem, async () => followConnect((await ours("connect", {})).job)),
    { class: done.connected ? "" : "main", disabled: !done.bundle });
  connectProblem.after_ = () => { if (!stop.hidden) connectButton.disabled = true; };
  const connectSection = h("section", {}, h("div", { class: "head" }, h("h2", {}, `4. Connect the ${it()}`), connectTag),
    h("p", { class: "soft" }, shelly ? "Puts the certificate and the key on the Shelly, points it at FLEX+'s broker, restarts it and waits until it is connected. What the local test left on it is removed."
      : "Builds the identity into the firmware, flashes the board and, over USB, follows its log until it has told FLEX+ that it started. Over Wi-Fi the log is not followed: see in FLEX+ that the board comes back online. The board forgets the interval and the rules of the local test, and asks FLEX+ for its own."),
    shelly ? hostChoice() : portChoice(), h("div", { class: "buttons" }, connectButton, stop), waiting, connectProblem, connectLog);
  if (device.job) {
    api(`jobs/${device.job}`).then((output) => { if (output.state === "running" && output.name.startsWith("Connect")) followConnect(device.job); }).catch(() => {});
  }

  // New firmware for a board that is installed: built here, and fetched by the board itself.
  const updateProblem = h("div", {});
  const updateLog = logBox("Build log of the update");
  const built = device.update;
  const updateButton = button(built ? "Build the update again" : "Build the update", doing(updateProblem, async () => {
    const { job } = await ours("update-build", {});
    const output = await new Promise((resolve) => follow(job, updateLog, resolve));
    if (output.state !== "ok") throw new Error(output.state === "stopped" ? "Stopped." : `This failed: ${output.step}. The end of the log says why.`);
    await again();
    announce("The update is built");
  }));
  const updateSection = !shelly && done.connected && h("section", {}, h("h2", {}, "Update it over the internet"),
    h("p", { class: "soft" }, "For a board that is installed, out of reach of the cable and of this network. This builds the firmware from the device's folder as it is now, with your calibration and this copy of the repository, and flashes nothing. ",
      "The board fetches the firmware itself when it gets the profile's ", h("code", {}, "update"), " command, and goes back to the firmware it had when the new one does not reach FLEX+ within 10 minutes. ",
      "It has to run firmware 2.1.0 or later for that: a board flashed before then needs one more flash here, over USB or over Wi-Fi."),
    h("div", { class: "buttons" }, updateButton), updateProblem,
    built && h("dl", {}, h("dt", {}, "File"), h("dd", {}, built.file), h("dt", {}, "MD5"), h("dd", {}, built.md5),
      h("dt", {}, "Size"), h("dd", {}, `${built.size} bytes`), h("dt", {}, "Built"), h("dd", {}, built.built)),
    built && note("warn", h("p", {}, "The file holds this board's private key and its Wi-Fi password. Put it at an HTTPS address that only this board gets, and that stops working soon after.")),
    built && h("p", {}, "The command for the board, on ", h("code", {}, `${device.id}/ems/cmd`), ", with the address of the file in place of ADDRESS and an id of its own:"),
    built && copyable(JSON.stringify({ type: "update", id: "update-1", url: "https://ADDRESS", md5: built.md5 })),
    built && h("p", { class: "soft" }, "The board answers ", h("code", {}, "update"), ", and after its restart ", h("code", {}, "updated"), " with the same id, or ", h("code", {}, "update_failed"), " from the firmware it had."),
    updateLog);

  return [
    ...title("Connect to FLEX+", `You register the ${it()} in FLEX+, and FLEX+ gives you its certificate.`),
    keyChoice, keySection, bundleSection, trySection, connectSection, done.connected && finished(), updateSection,
  ];
}

function finished() {
  const shelly = isShelly();
  const channels = device.channels || [];
  const names = channels.map((channel) => channel.name || channel.key).join(", ");
  return h("section", {}, h("h2", {}, "Done: check it in FLEX+, and link it"),
    h("p", {}, "On the project's ", h("strong", {}, "Devices"), " page, open the device:"),
    h("ol", {},
      h("li", {}, h("strong", {}, "Last seen"), " shows a time."),
      h("li", {}, `The ${it()} asks FLEX+ for its reporting interval, and FLEX+ sends it, usually within a minute. `, h("strong", {}, "Last state"),
        " then reads \"Reporting interval stored\". If it does not after a few minutes, choose ", h("strong", {}, "Send interval again"), "."),
      h("li", {}, "The first report comes at the next multiple of the interval, and has no power yet. ", h("strong", {}, "Status"), " turns Online."),
      h("li", {}, "Choose ", h("strong", {}, "Live"), shelly ? " with a load running, and see its power." : " with a load through a clamp, and see its power."),
      channels.length > 0 && h("li", {}, "Under ", h("strong", {}, "Channels"), `, FLEX+ lists what the ${it()} measures by name: ${names}. They appear once the ${it()} has answered its interval.`)),
    h("p", {}, "Then link it, which is a step of its own:"),
    h("ol", {},
      channels.length > 0
        ? h("li", {}, "Per channel, choose ", h("strong", {}, "Link to an asset"), " on the device's page, or open the asset and choose ", h("strong", {}, "Add sensor"),
          ", then the sensor kind ", h("strong", {}, "Device of this project"), " and the channel. Each channel goes to the asset whose circuit it measures.")
        : h("li", {}, "Open the asset the device measures and choose ", h("strong", {}, "Add sensor"), ", then the sensor kind ", h("strong", {}, "Device of this project"), " and this device."),
      h("li", {}, "Set ", h("strong", {}, "Alarm when silent for (min)"), ". The alarm for a silent device starts now, with the link."),
      device.relay.on && h("li", {}, "Link the relay: under Actuators choose ", h("strong", {}, "Add actuator"), `, with this device id and ${shelly ? (device.shelly.switches.length > 1 ? `the switch id of the switch FLEX+ should steer: ${device.shelly.switches.join(" or ")}` : `switch id ${device.shelly.switches[0]}`) : "switch id 0"}. See `, link(DOCS + "docs/register-in-flexplus.md#link-a-switch-as-an-actuator", "Link a switch as an actuator"), ".")),
    h("p", {}, link(DOCS + "docs/check-it-works.md", "Check it works"), " has the rest, and what each failure looks like."),
    note("warn", h("p", {}, "Keep ", h("code", {}, device.folder), " private. It holds the passwords and the private key, also in its build folder. Keep it off shared drives and out of every repository.")),
    h("div", { class: "buttons" }, button("Back to Start", async () => { status = await api("status"); device = null; go(0); }, { class: "main" })));
}

// --------------------------------------------------------------------------------------------

const PAGES = {
  "esp32-ct": [start, deviceType, connectBoard, electricalData, networkData, check, connectFlexplus],
  shelly: [start, deviceType, findShelly, shellyRelay, shellyNetwork, check, connectFlexplus],
};

(async () => {
  try {
    status = await api("status");
    document.getElementById("demo").hidden = !status.demo;
    chosen = memory("chosen") === "shelly" ? "shelly" : "esp32-ct";
    const known = memory("device");
    const last = Number(memory("step") || 0);
    if (known && status.devices.some((item) => item.id === known)) device = await api(`devices/${known}`);
    go(last, false);
  } catch (error) {
    page.replaceChildren(h("h1", {}, "The wizard cannot be used here"), note("bad", h("p", {}, error.message)));
  }
})();
