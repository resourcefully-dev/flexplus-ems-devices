// The FLEX+ MQTT profile, version 1, for an ESPHome board with CT clamps.
//
// The board is a meter. It reports energy counters and average power on a fixed clock, serves the
// live view, says what it is in an info message and answers every command. With a relay it is a
// meter with one switch, switch_id 0: it carries out reduce and release within the rules FLEX+
// sent, and releases on its own by the fallback rules of spec/meters-and-switches.md. Without one
// it answers as "A device without a switch" there says.
//
// It reports in one of two forms, chosen for the board in the YAML:
//
//   "phases"    one to three clamps on the phases of one connection: a total and L1 to L3.
//   "channels"  each clamp on a circuit of its own: one channel per clamp, with the key and the
//               name the YAML gives it, and no total. Up to MAX_CLAMPS clamps.
//
// The YAML feeds it clamp readings and passes it MQTT and relay events:
//
//   flexplus::meter.begin("<thing>", id(sntp_time), "<form>", "<settings>");   on boot
//   flexplus::meter.set_channel(<clamp>, "<key>", "<name>");  on boot, per clamp, for channels
//   flexplus::meter.sample(<clamp>, <amps>, <volts>);  on every clamp reading
//   flexplus::meter.on_connect();                      on every MQTT (re)connect
//   flexplus::meter.on_command(x);                     on every message on <thing>/ems/cmd
//   flexplus::meter.tick();                            every second
//   flexplus::meter.live_tick();                       every two seconds
//   flexplus::meter.save();                            on shutdown
//   flexplus::meter.set_switch(<function>);            on boot, with a relay: how to turn it on/off
//   flexplus::meter.switch_changed(<on>);              whenever the relay turned on or off
//   flexplus::meter.set_updater(<build>, <fetch>, <go back>);  on boot, to take the update command
//
// The relay on is "reduced". It is off at every start, and off again whenever anything but a
// reduce turns it on. A clock that goes back more than a few seconds while reduced counts as lost,
// and the longest reduction is also measured on millis(), so no time server can stretch one.
//
// With an updater it takes the update command: it fetches new firmware from the address FLEX+
// sends and restarts into it. The firmware it had stays on the board, and comes back when the new
// one has not reached the broker within UPDATE_CONNECT_MS of its start.
//
// A CT clamp measures the size of the current and not its direction, so the board counts every
// watt as import and its export counter stays 0. Power is the current times a nominal voltage.

#pragma once

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <functional>
#include <string>
#include <utility>

#include "esphome/components/json/json_util.h"
#include "esphome/components/mqtt/mqtt_client.h"
#include "esphome/components/time/real_time_clock.h"
#include "esphome/core/hal.h"
#include "esphome/core/helpers.h"
#include "esphome/core/log.h"
#include "esphome/core/preferences.h"

namespace flexplus {

static const char *const TAG = "flexplus";

// What the info message says the board is, and which firmware it runs. The version is
// MAJOR.MINOR.PATCH and goes up with every change to the firmware; a release is the git tag
// esp32-ct-v<version>. tools/firmware_manifest.py reads both lines, and CI checks them.
static const char *const MODEL = "esp32-ct";
static const char *const FIRMWARE_VERSION = "2.1.0";

static const int PHASES = 3;
// The clamps a board can have: the ESP32's ADC1 has eight inputs. In the phases form only the
// first PHASES count.
static const int MAX_CLAMPS = 8;
static const size_t CHANNEL_KEY_MAX = 8;
static const size_t CHANNEL_NAME_MAX = 32;
// The reporting intervals the profile allows: whole numbers of at least 60 that divide 900.
static const uint32_t ALLOWED_INTERVALS[] = {60, 75, 90, 100, 150, 180, 225, 300, 450, 900};
// Two clamp readings further apart than this are not integrated: the board was busy or stalled.
static const uint32_t SAMPLE_GAP_MAX_MS = 30000;
// A clamp reading older than this is not shown in the live view.
static const uint32_t LIVE_MAX_AGE_MS = 10000;
static const size_t ID_MAX_LEN = 64;
static const int64_t DAY_SECONDS = 86400;
// While reduced, the daily count and the end so far are written at least this often.
static const int64_t DAY_SAVE_SECONDS = 60;
// A clock this far back, or less, was corrected: every time sync steps it a little. Further back
// is another clock, and what was measured on the old one does not hold.
static const int64_t CLOCK_TOLERANCE_SECONDS = 5;
static const size_t UPDATE_URL_MAX = 512;
// The answer to an update goes out before the download starts: the board does nothing else then.
static const uint32_t UPDATE_START_MS = 2000;
// A new firmware that has not reached the broker this long after its start gives way to the old one.
static const uint32_t UPDATE_CONNECT_MS = 600000;

// The five relay rules in the order the profile checks them, with the ceilings the board holds
// itself: only new firmware changes them, so FLEX+ cannot cut a circuit without limit.
// min_gap_minutes has no ceiling in the profile; this one is what the board can store.
enum RuleIndex { MAX_REDUCE, MIN_GAP, DAILY_CAP, HEARTBEAT_TIMEOUT, SWITCH_ID, RULE_COUNT };
struct RuleBounds {
  const char *name;
  int32_t min;
  int32_t max;
};
static const RuleBounds RULES[RULE_COUNT] = {
    {"max_reduce_minutes", 1, 120},       {"min_gap_minutes", 5, INT32_MAX}, {"daily_cap_minutes", 1, 480},
    {"heartbeat_timeout_minutes", 2, 15}, {"switch_id", 0, 0},
};

// The counters of the phases form, as every board has kept them from the first firmware on. The
// channels form keeps each channel's counter under its own key, and leaves this one as it is.
struct StoredEnergy {
  double import_wh[PHASES];
};

struct StoredRules {
  int32_t value[RULE_COUNT];
};

// The UTC day as days since 1970, the seconds reduced in it, and the end of the last reduction in
// unix seconds: while reduced, the time of the write.
struct StoredDay {
  int64_t day;
  int64_t seconds;
  int64_t end;
};

// The update the board is in the middle of: the command's id, and the build that took it. It is
// held across the restart, so the firmware that starts knows whether it is the new one.
struct StoredUpdate {
  uint32_t build;
  uint8_t pending;
  char id[ID_MAX_LEN + 1];
};

class Meter {
 public:
  // form: "channels", or anything else for phases. settings: a name for where the stored interval
  // and rules come from, "local" for the test broker and "flexplus" for FLEX+. When the board held
  // another name before, it forgets both: what a test left is not what FLEX+ registered, and
  // without an interval the board asks FLEX+ for one by saying no_config.
  void begin(const std::string &thing, esphome::time::RealTimeClock *clock, const std::string &form = "phases",
             const std::string &settings = "") {
    this->thing_ = thing;
    this->clock_ = clock;
    this->channels_ = form == "channels";
    this->topic_telemetry_ = thing + "/ems/telemetry";
    this->topic_state_ = thing + "/ems/state";
    this->topic_live_ = thing + "/ems/live";
    this->topic_info_ = thing + "/ems/info";

    this->pref_interval_ =
        esphome::global_preferences->make_preference<uint32_t>(esphome::fnv1_hash("flexplus_interval"), true);
    this->pref_energy_ =
        esphome::global_preferences->make_preference<StoredEnergy>(esphome::fnv1_hash("flexplus_energy"), true);
    this->pref_rules_ =
        esphome::global_preferences->make_preference<StoredRules>(esphome::fnv1_hash("flexplus_rules"), true);
    this->pref_day_ = esphome::global_preferences->make_preference<StoredDay>(esphome::fnv1_hash("flexplus_day"), true);
    this->pref_settings_ =
        esphome::global_preferences->make_preference<uint32_t>(esphome::fnv1_hash("flexplus_settings"), true);
    this->pref_carried_ =
        esphome::global_preferences->make_preference<uint8_t>(esphome::fnv1_hash("flexplus_carried"), true);
    this->pref_update_ =
        esphome::global_preferences->make_preference<StoredUpdate>(esphome::fnv1_hash("flexplus_update"), true);
    StoredUpdate update{};
    if (this->pref_update_.load(&update) && update.pending == 1) {
      update.id[ID_MAX_LEN] = 0;
      this->update_ = update;
    }
    this->begun_ms_ = esphome::millis();

    // A board that never stored a name keeps what it holds: it may be in use at FLEX+.
    uint32_t tag = esphome::fnv1_hash(settings), held = 0;
    bool forget = !settings.empty() && this->pref_settings_.load(&held) && held != tag;
    if (!settings.empty() && (forget || !this->pref_settings_.load(&held))) {
      this->pref_settings_.save(&tag);
      esphome::global_preferences->sync();
    }
    if (forget) {
      // Written over, or the next start would read them again.
      uint32_t none = 0;
      StoredRules no_rules{};
      this->pref_interval_.save(&none);
      this->pref_rules_.save(&no_rules);
      esphome::global_preferences->sync();
      ESP_LOGI(TAG, "Now set for %s: the stored interval and rules are forgotten", settings.c_str());
    }

    uint32_t interval = 0;
    if (!forget && this->pref_interval_.load(&interval) && interval_allowed(interval)) {
      this->interval_ = interval;
    }
    StoredEnergy energy{};
    if (this->pref_energy_.load(&energy)) {
      for (int i = 0; i < PHASES; i++) {
        if (std::isfinite(energy.import_wh[i]) && energy.import_wh[i] >= 0) {
          this->phase_wh_[i] = energy.import_wh[i];
          this->phase_wh_held_[i] = true;
        }
      }
    }
    uint8_t carried = 0;
    this->carried_ = this->pref_carried_.load(&carried) && carried == 1;
    this->begun_ = true;
    for (int i = 0; i < MAX_CLAMPS; i++)
      this->restore(i);
    StoredRules rules{};
    if (!forget && this->pref_rules_.load(&rules)) {
      this->rules_held_ = true;
      for (int i = 0; i < RULE_COUNT; i++)
        this->rules_held_ = this->rules_held_ && in_range(i, rules.value[i]);
      if (this->rules_held_)
        this->rules_ = rules;
    }
    // A reduction the board stopped in ended at its last write. accrue() zeroes an earlier day's count.
    StoredDay day{};
    if (this->pref_day_.load(&day) && day.day >= 0 && day.seconds >= 0 && day.end >= 0) {
      this->used_day_ = day.day;
      this->used_ = day.seconds;
      this->last_release_ = day.end;
    }
    this->start_pending_ = true;
    ESP_LOGI(TAG, "Thing %s, %s, reporting interval %s", thing.c_str(), this->channels_ ? "channels" : "phases",
             this->interval_ ? std::to_string(this->interval_).c_str() : "none yet");
  }

  // The circuit a clamp is on, for the channels form: its key in every message, and the name the
  // info message gives it. The order of this and begin() does not matter. A key or a name FLEX+
  // would refuse is refused here, and the clamp is then not reported. Without a key, as in the
  // phases form, nothing happens.
  void set_channel(int clamp, const std::string &key, const std::string &name) {
    if (clamp < 1 || clamp > MAX_CLAMPS || key.empty())
      return;
    if (!channel_key_ok(key) || !channel_name_ok(name)) {
      ESP_LOGE(TAG, "Clamp %d: channel key '%s' or name '%s' is not allowed, so it is not reported", clamp, key.c_str(),
               name.c_str());
      return;
    }
    for (const Clamp &other : this->clamps_) {
      if (other.key == key) {
        ESP_LOGE(TAG, "Clamp %d: channel key '%s' is taken by another clamp, so it is not reported", clamp, key.c_str());
        return;
      }
    }
    this->clamps_[clamp - 1].key = key;
    this->clamps_[clamp - 1].name = name;
    this->restore(clamp - 1);
  }

  // The relay, as a function that turns it on (true, reduced) or off. Without it the board is a
  // meter without a switch. The order of this and begin() does not matter.
  void set_switch(std::function<void(bool)> set_relay) {
    this->set_relay_ = std::move(set_relay);
    this->set_relay_(false);
  }

  // What it takes to update: a number that differs between two builds of the firmware, a function
  // that fetches a firmware and restarts into it, returning only when that failed, and one that
  // restarts into the firmware the board had before, returning false when it cannot. Without it the
  // board answers an update as a command it does not know. The order of this and begin() does not
  // matter.
  void set_updater(uint32_t build, std::function<void(const std::string &, const std::string &)> fetch,
                   std::function<bool()> go_back) {
    this->build_ = build;
    this->fetch_ = std::move(fetch);
    this->go_back_ = std::move(go_back);
  }

  // The relay turned on or off, by this class or by anything else: Home Assistant, an automation.
  void switch_changed(bool on) {
    if (!this->set_relay_ || on == this->reduced_)
      return;  // As this class left it.
    if (on) {
      ESP_LOGW(TAG, "Relay turned on without a reduce: turning it off");
      this->set_relay_(false);
    } else {
      this->release("switch_off");
    }
  }

  // One clamp reading: the RMS current in A, and the nominal voltage that turns it into W.
  void sample(int clamp, float amps, float volts) {
    if (clamp < 1 || clamp > MAX_CLAMPS)
      return;
    Clamp &p = this->clamps_[clamp - 1];
    uint32_t now = esphome::millis();
    if (std::isnan(amps)) {
      p.amps = NAN;
      p.watts = NAN;
      return;
    }
    float watts = amps * volts;
    if (watts < 0)
      watts = 0;
    if (p.active && p.last_sample_ms != 0) {
      uint32_t dt = now - p.last_sample_ms;
      if (dt <= SAMPLE_GAP_MAX_MS) {
        float before = std::isnan(p.watts) ? watts : p.watts;
        p.import_wh += (before + watts) / 2.0 * dt / 3600000.0;
      }
    }
    p.active = true;
    p.amps = amps;
    p.watts = watts;
    p.last_sample_ms = now;
  }

  // Power now on a clamp, for a sensor on the board's own web page or log. NAN when unknown.
  float power_now(int clamp) const {
    if (clamp < 1 || clamp > MAX_CLAMPS)
      return NAN;
    return this->clamps_[clamp - 1].watts;
  }

  // ESPHome runs this just before its client takes messages, and drops what is published here. So
  // greet() sends what is due, from the next tick or before the answer to a command.
  void on_connect() { this->greeting_due_ = true; }

  void on_command(const std::string &payload) {
    ESP_LOGI(TAG, "<- cmd %s", payload.c_str());
    this->greet();
    JsonDocument doc = esphome::json::parse_json(payload);
    if (!doc.is<JsonObject>()) {
      this->publish_state("bad_command");
      return;
    }
    JsonObject cmd = doc.as<JsonObject>();

    std::string id;
    JsonVariant id_value = cmd["id"];
    if (!id_value.isNull()) {
      if (!id_value.is<const char *>() || std::strlen(id_value.as<const char *>()) > ID_MAX_LEN) {
        this->publish_state("bad_command");
        return;
      }
      id = id_value.as<std::string>();
    }

    std::string type;
    if (cmd["type"].is<const char *>())
      type = cmd["type"].as<std::string>();

    if (type == "heartbeat") {
      this->handle_heartbeat(cmd, id);
    } else if (type == "config") {
      this->handle_config(cmd, id);
    } else if (type == "rules") {
      this->handle_rules(cmd, id);
    } else if (type == "watch") {
      this->handle_watch(cmd, id);
    } else if (type == "update" && this->fetch_) {
      this->handle_update(cmd, id);
    } else if ((type == "reduce" || type == "release") && !this->has_rules()) {
      this->publish_state("no_rules", id);
    } else if (type == "reduce") {
      this->handle_reduce(cmd, id);
    } else if (type == "release") {
      this->release("release", id);
    } else {
      // setpoint and stop are a battery's; anything else is not a command.
      this->publish_state("bad_command", id);
    }
  }

  // Every second: release the relay when a fallback rule holds, then take a report when the clock
  // reaches a multiple of the reporting interval.
  void tick() {
    this->greet();
    this->run_update();
    this->check_switch();
    this->settle_clock();
    if (!this->synced() || this->interval_ == 0)
      return;
    int64_t now = this->now();
    int64_t slot = now - now % this->interval_;
    if (this->last_slot_ < 0) {
      // First synced second since start or since a new interval: report only from a multiple on.
      if (now - slot <= 1)
        this->report(slot);
      else
        this->last_slot_ = slot;
      return;
    }
    if (slot > this->last_slot_) {
      // The next multiple, or after a step forward the latest of those passed (one report only).
      this->report(slot);
    } else if (slot < this->last_slot_) {
      // The clock stepped back: report from the next multiple it reaches on. That report's
      // averages are null, since the previous report's ts is not earlier than its own.
      this->last_slot_ = slot;
    }
  }

  // Every two seconds: one live message while a watch runs.
  void live_tick() {
    if (!this->synced()) {
      this->watch_end_ = 0;  // A watch ends when the clock stops being synced.
      return;
    }
    int64_t now = this->now();
    if (now >= this->watch_end_)
      return;
    uint32_t now_ms = esphome::millis();
    bool any = false;
    float total = 0;
    for (int i = 0; i < MAX_CLAMPS; i++) {
      if (this->reported(i) && this->live_ok(this->clamps_[i], now_ms)) {
        any = true;
        total += this->clamps_[i].watts;
      }
    }
    if (!any)
      return;  // A device that cannot read power_w, or any channel's power, skips the message.
    std::string payload = esphome::json::build_json([&](JsonObject root) {
      root["v"] = 1;
      root["ts"] = now;
      if (!this->channels_)
        root["power_w"] = round_to(total, 10);  // A message with channels carries no total.
      for (int i = 0; i < MAX_CLAMPS; i++) {
        const Clamp &p = this->clamps_[i];
        if (!this->reported(i) || !this->live_ok(p, now_ms))
          continue;
        std::string suffix = this->suffix(i);
        root["power_w" + suffix] = round_to(p.watts, 10);
        root["current_a" + suffix] = round_to(p.amps, 100);
      }
    });
    this->publish(this->topic_live_, payload, 0, false);
  }

  // Store the energy counters now, and a running reduction, so a restart does not lose them.
  void save() {
    if (this->reduced_ && this->clock_ok()) {
      int64_t t = this->now();
      this->accrue(t);
      this->save_day(t);
    }
    if (this->channels_) {
      // Each channel's counter under its own key. The counters of the phases form stay as they are.
      for (Clamp &p : this->clamps_) {
        if (!p.key.empty())
          p.pref.save(&p.import_wh);
      }
      if (!this->carried_) {
        uint8_t carried = 1;
        this->carried_ = this->pref_carried_.save(&carried);
      }
    } else {
      StoredEnergy energy{};
      for (int i = 0; i < PHASES; i++)
        energy.import_wh[i] = this->clamps_[i].import_wh;
      this->pref_energy_.save(&energy);
    }
    esphome::global_preferences->sync();
  }

 private:
  struct Clamp {
    bool active{false};
    float amps{NAN};
    float watts{NAN};
    uint32_t last_sample_ms{0};
    double import_wh{0};
    std::string key;   // channels form: the channel's key; empty without one
    std::string name;  // channels form: what the info message calls the channel
    esphome::ESPPreferenceObject pref;  // channels form: where its counter is kept
  };

  // 1 to 8 lower-case letters and digits, starting with a letter, and never a phase's suffix.
  static bool channel_key_ok(const std::string &key) {
    if (key.empty() || key.size() > CHANNEL_KEY_MAX || key == "l1" || key == "l2" || key == "l3")
      return false;
    if (key[0] < 'a' || key[0] > 'z')
      return false;
    for (char c : key) {
      if (!((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9')))
        return false;
    }
    return true;
  }

  // 1 to 32 characters of UTF-8, none of them a control character.
  static bool channel_name_ok(const std::string &name) {
    size_t characters = 0;
    for (size_t i = 0; i < name.size(); i++) {
      uint8_t c = (uint8_t) name[i];
      if (c < 0x20 || c == 0x7f)
        return false;
      if (c == 0xc2 && i + 1 < name.size() && (uint8_t) name[i + 1] >= 0x80 && (uint8_t) name[i + 1] <= 0x9f)
        return false;  // U+0080 to U+009F
      if ((c & 0xc0) != 0x80)
        characters++;  // not a continuation byte
    }
    return characters >= 1 && characters <= CHANNEL_NAME_MAX;
  }

  // Whether the clamp is in the board's messages: a channel with a key, or one of the phases.
  bool reported(int i) const { return this->channels_ ? !this->clamps_[i].key.empty() : i < PHASES; }
  std::string suffix(int i) const {
    return this->channels_ ? "_" + this->clamps_[i].key : "_l" + std::to_string(i + 1);
  }

  // The counter a clamp carries on from, once both begin() and, for a channel, set_channel() ran.
  void restore(int i) {
    if (!this->begun_)
      return;
    Clamp &p = this->clamps_[i];
    if (!this->channels_) {
      if (i < PHASES && this->phase_wh_held_[i])
        p.import_wh = this->phase_wh_[i];
      return;
    }
    if (p.key.empty())
      return;
    p.pref = esphome::global_preferences->make_preference<double>(esphome::fnv1_hash("flexplus_wh_" + p.key), true);
    double wh = 0;
    if (p.pref.load(&wh) && std::isfinite(wh) && wh >= 0) {
      p.import_wh = wh;
    } else if (!this->carried_ && i < PHASES && this->phase_wh_held_[i]) {
      // The board's first start with channels: the clamp's counter carries on from its phase's.
      p.import_wh = this->phase_wh_[i];
    }
  }

  static bool interval_allowed(uint32_t s) {
    for (uint32_t a : ALLOWED_INTERVALS) {
      if (a == s)
        return true;
    }
    return false;
  }

  // A JSON number without a fractional part, either 300 or 300.0.
  static bool whole(JsonVariant v, double &out) {
    if (!v.is<double>())
      return false;
    double d = v.as<double>();
    if (!std::isfinite(d) || std::floor(d) != d)
      return false;
    out = d;
    return true;
  }

  static bool in_range(int rule, double value) { return value >= RULES[rule].min && value <= RULES[rule].max; }

  static double round_to(double value, double per_unit) { return std::round(value * per_unit) / per_unit; }

  bool synced() const { return this->clock_ != nullptr && this->clock_->now().is_valid(); }
  int64_t now() const { return (int64_t) this->clock_->now().timestamp; }
  // Synced, and not gone back since the last check of a running reduction: every limit on the
  // reduction would move away with it, so such a clock counts as lost until the relay is off.
  bool clock_ok() const {
    return this->synced() && (!this->reduced_ || this->now() >= this->accrued_at_ - CLOCK_TOLERANCE_SECONDS);
  }

  bool live_ok(const Clamp &p, uint32_t now_ms) const {
    return p.active && !std::isnan(p.watts) && now_ms - p.last_sample_ms <= LIVE_MAX_AGE_MS;
  }
  // Whether a channel's counter is current: its clamp gave a reading, and not too long ago.
  bool readable(const Clamp &p, uint32_t now_ms) const {
    return p.active && !std::isnan(p.watts) && now_ms - p.last_sample_ms <= SAMPLE_GAP_MAX_MS;
  }

  void handle_config(JsonObject cmd, const std::string &id) {
    double s;
    if (!whole(cmd["report_interval_seconds"], s) || s < 0 || s > 900 || !interval_allowed((uint32_t) s)) {
      this->publish_state("bad_config", id);
      return;
    }
    uint32_t interval = (uint32_t) s;
    if (interval != this->interval_) {
      this->interval_ = interval;
      this->pref_interval_.save(&interval);
      esphome::global_preferences->sync();
      // Report from the next multiple of the new interval on, with null averages first.
      this->last_slot_ = -1;
      this->have_prev_ = false;
    }
    ESP_LOGI(TAG, "Reporting interval %u s", (unsigned) this->interval_);
    this->publish_state("config", id);
    // Right after the answer, also when the interval did not change: FLEX+ dropped whatever the
    // board sent before it was registered, and registering sends a config.
    this->publish_info();
  }

  bool has_rules() const { return this->set_relay_ && this->rules_held_; }
  int64_t rule_seconds(RuleIndex rule) const { return (int64_t) this->rules_.value[rule] * 60; }

  // Count the reduced seconds up to t in t's UTC day. Seconds a corrected clock repeats count once.
  void accrue(int64_t t) {
    if (this->reduced_)
      t = std::max(t, this->accrued_at_);
    int64_t day = t / DAY_SECONDS;
    if (day > this->used_day_) {
      this->used_day_ = day;
      this->used_ = this->reduced_ ? t - std::max(this->accrued_at_, day * DAY_SECONDS) : 0;
    } else if (this->reduced_) {
      this->used_ += t - this->accrued_at_;
    }
    this->accrued_at_ = t;
  }

  // While reduced, end is when the reduction counts as ended if the board stops.
  void save_day(int64_t end) {
    this->day_saved_at_ = end;
    StoredDay day{this->used_day_, this->used_, end};
    this->pref_day_.save(&day);
    esphome::global_preferences->sync();
  }

  bool cap_reached(int64_t t) {
    this->accrue(t);
    return this->used_ >= this->rule_seconds(DAILY_CAP);
  }
  bool heartbeat_lost(int64_t t) const { return t - this->last_heartbeat_ > this->rule_seconds(HEARTBEAT_TIMEOUT); }
  // On the clock, or on the board's own counter, which needs no time source. 120 minutes is far
  // below where millis() wraps.
  bool max_reached(int64_t t) const {
    int64_t max = this->rule_seconds(MAX_REDUCE);
    uint32_t elapsed_ms = esphome::millis() - this->reduced_since_ms_;
    return t >= this->reduced_since_ + max || elapsed_ms >= max * 1000;
  }

  // Released, and the reduction ends now. Without a clock it ends at the last synced check.
  void end_reduction() {
    bool was_reduced = this->reduced_;
    int64_t t = this->clock_ok() ? this->now() : this->accrued_at_;
    if (was_reduced)
      this->accrue(t);
    this->reduced_ = false;  // Before the relay moves, so switch_changed() knows who did it.
    this->set_relay_(false);
    if (was_reduced) {
      this->last_release_ = t;
      this->save_day(t);
    }
  }

  void release(const char *reason, const std::string &id = "") {
    this->end_reduction();
    this->publish_state(reason, id);
  }

  // The fallback rule that releases at t, or nullptr. When several hold, the profile sets the order.
  const char *release_reason() {
    if (!this->clock_ok())
      return "time_not_synced";
    int64_t t = this->now();
    if (this->heartbeat_lost(t))
      return "heartbeat_timeout";
    if (this->max_reached(t))
      return "max_duration";
    if (this->cap_reached(t))
      return "daily_cap";
    return t >= this->until_ ? "until_passed" : nullptr;
  }

  void check_switch() {
    if (!this->reduced_)
      return;
    const char *reason = this->release_reason();
    if (reason != nullptr) {
      this->release(reason);
      return;
    }
    // No rule released, so cap_reached() counted up to now.
    if (this->accrued_at_ - this->day_saved_at_ >= DAY_SAVE_SECONDS)
      this->save_day(this->accrued_at_);
  }

  // While released, let go of times that lie ahead of the clock: they come from a clock that no
  // longer holds. A heartbeat is dropped. The last reduction's end becomes now, so one whole gap
  // follows. A later day's count becomes today's, so the cap is back tomorrow.
  void settle_clock() {
    if (!this->synced() || this->reduced_)
      return;
    int64_t t = this->now();
    if (this->last_heartbeat_ > t + CLOCK_TOLERANCE_SECONDS)
      this->last_heartbeat_ = 0;
    bool end_ahead = this->last_release_ > t + CLOCK_TOLERANCE_SECONDS;
    bool day_ahead = this->used_day_ > t / DAY_SECONDS;
    if (end_ahead)
      this->last_release_ = t;
    if (day_ahead)
      this->used_day_ = t / DAY_SECONDS;
    if (end_ahead || day_ahead)
      this->save_day(this->last_release_);
  }

  void handle_heartbeat(JsonObject cmd, const std::string &id) {
    if (!cmd["ts"].is<double>()) {
      this->publish_state("bad_command", id);
    } else if (this->synced()) {
      this->settle_clock();  // Or a held time ahead of the clock would win from this heartbeat.
      // Never later than the board's own clock, so a replayed or early heartbeat buys nothing.
      this->last_heartbeat_ = std::max(this->last_heartbeat_, std::min(cmd["ts"].as<double>(), (double) this->now()));
    }
  }

  // Why a reduce is refused, or nullptr. The order is the profile's.
  const char *rejection(JsonObject cmd) {
    if (!this->clock_ok())
      return "time_not_synced";
    int64_t t = this->now();
    if (!cmd["until"].is<double>() || cmd["until"].as<double>() <= t)
      return "bad_until";
    if (this->heartbeat_lost(t))
      return "no_heartbeat";
    if (this->reduced_ && this->max_reached(t))
      return "max_duration";
    if (!this->reduced_ && t - this->last_release_ < this->rule_seconds(MIN_GAP))
      return "min_gap";
    return this->cap_reached(t) ? "daily_cap" : nullptr;
  }

  void handle_reduce(JsonObject cmd, const std::string &id) {
    this->settle_clock();
    const char *reason = this->rejection(cmd);
    if (reason != nullptr) {
      this->publish_state(reason, id);
      return;
    }
    this->until_ = cmd["until"].as<double>();
    if (!this->reduced_) {
      int64_t t = this->accrued_at_;  // rejection() counted up to now.
      this->reduced_ = true;
      this->reduced_since_ = t;
      this->reduced_since_ms_ = esphome::millis();
      // Written before the relay moves: if the board resets on it, the gap and the count hold.
      this->save_day(t);
    }
    this->set_relay_(true);
    this->publish_state("reduce", id);
  }

  void handle_rules(JsonObject cmd, const std::string &id) {
    StoredRules next{};
    for (int i = 0; i < RULE_COUNT; i++) {
      const char *name = RULES[i].name;
      double value;
      if (!whole(cmd[name], value)) {
        this->publish_state("bad_command", id, name);
        return;
      }
      // Without a relay, no switch_id names a switch the board has.
      if (!in_range(i, value) || (i == SWITCH_ID && !this->set_relay_)) {
        this->publish_state("rules_above_ceiling", id, name);
        return;
      }
      next.value[i] = (int32_t) value;
    }
    // A running reduction goes on; one the new rules forbid ends at the next check.
    this->rules_ = next;
    this->rules_held_ = true;
    this->pref_rules_.save(&next);
    esphome::global_preferences->sync();
    this->publish_state("rules", id);
  }

  void handle_watch(JsonObject cmd, const std::string &id) {
    double seconds;
    if (!whole(cmd["seconds"], seconds) || seconds < 1 || seconds > 300) {
      this->publish_state("bad_command", id);
      return;
    }
    if (!this->synced()) {
      this->publish_state("time_not_synced", id);
      return;
    }
    int64_t end = this->now() + (int64_t) seconds;
    if (end > this->watch_end_)
      this->watch_end_ = end;
    // No state message for a valid watch: the live messages are the answer.
  }

  // 32 hexadecimal digits in lower case.
  static bool md5_ok(const std::string &md5) {
    if (md5.size() != 32)
      return false;
    for (char c : md5) {
      if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f')))
        return false;
    }
    return true;
  }

  void handle_update(JsonObject cmd, const std::string &id) {
    std::string url = cmd["url"].is<const char *>() ? cmd["url"].as<std::string>() : "";
    std::string md5 = cmd["md5"].is<const char *>() ? cmd["md5"].as<std::string>() : "";
    // Without an id nothing could say later which update ended.
    if (id.empty() || url.size() > UPDATE_URL_MAX || url.size() <= 8 || url.compare(0, 8, "https://") != 0 ||
        !md5_ok(md5)) {
      this->publish_state("bad_update", id);
      return;
    }
    if (this->reduced_ || this->update_due_) {
      this->publish_state("busy", id);
      return;
    }
    // Stored before the answer: a board that stops while it fetches says update_failed when it starts.
    StoredUpdate update{this->build_, 1, {}};
    std::strncpy(update.id, id.c_str(), ID_MAX_LEN);
    this->update_ = update;
    this->pref_update_.save(&update);
    esphome::global_preferences->sync();
    this->update_url_ = url;
    this->update_md5_ = md5;
    this->update_due_ = true;
    this->update_at_ms_ = esphome::millis();
    this->publish_state("update", id);
  }

  void forget_update() {
    this->update_ = StoredUpdate{};
    this->pref_update_.save(&this->update_);
    esphome::global_preferences->sync();
  }

  // Every second. Fetches the firmware of an accepted update, a moment after its answer. And on a
  // new firmware that has not reached the broker in time, goes back to the one before it, which
  // then says update_failed.
  void run_update() {
    if (this->update_due_ && esphome::millis() - this->update_at_ms_ >= UPDATE_START_MS) {
      this->save();
      ESP_LOGI(TAG, "Update: fetching the firmware");
      this->fetch_(this->update_url_, this->update_md5_);  // restarts the board, or returns: it failed
      this->update_due_ = false;
      std::string id(this->update_.id);
      this->forget_update();
      this->publish_state("update_failed", id);
      return;
    }
    bool is_new = this->update_.pending == 1 && this->build_ != 0 && this->update_.build != this->build_;
    if (is_new && !this->went_back_ && esphome::millis() - this->begun_ms_ >= UPDATE_CONNECT_MS) {
      this->went_back_ = true;  // once: when it cannot go back, the board stays on this firmware and keeps trying
      ESP_LOGE(TAG, "Update: no connection to the broker with this firmware, going back to the one before");
      this->save();
      if (!this->go_back_ || !this->go_back_())
        ESP_LOGE(TAG, "Update: the firmware before this one cannot be started");
    }
  }

  // After the start states of a board that restarted in the middle of an update: updated from
  // another build than the one that took the command, update_failed from the same one.
  bool settle_update() {
    bool is_new = this->update_.build != this->build_;
    bool sent = this->publish_state(is_new ? "updated" : "update_failed", std::string(this->update_.id));
    if (sent)
      this->forget_update();
    return sent;
  }

  // The channels form: each channel's own counters and average, and no total. A channel whose clamp
  // gives no reading is left out, and with none to report no report is taken.
  void report_channels(int64_t ts) {
    uint32_t now_ms = esphome::millis();
    bool in[MAX_CLAMPS];
    bool any = false;
    for (int i = 0; i < MAX_CLAMPS; i++) {
      in[i] = this->reported(i) && this->readable(this->clamps_[i], now_ms);
      any = any || in[i];
    }
    if (!any) {
      // Every channel is left out of this one, so the next report has no averages.
      ESP_LOGW(TAG, "No report for %lld: no channel could be read", (long long) ts);
      for (bool &was : this->prev_phase_active_)
        was = false;
      return;
    }
    bool counts = this->have_prev_ && ts > this->prev_ts_;
    double dts = (double) (ts - this->prev_ts_);

    std::string payload = esphome::json::build_json([&](JsonObject root) {
      root["v"] = 1;
      root["ts"] = ts;
      for (int i = 0; i < MAX_CLAMPS; i++) {
        if (!in[i])
          continue;
        const Clamp &p = this->clamps_[i];
        std::string suffix = this->suffix(i);
        root["energy_import_wh" + suffix] = round_to(p.import_wh, 1000);
        root["energy_export_wh" + suffix] = 0;
        // Null as well when the previous report left the channel out.
        if (counts && this->prev_phase_active_[i] && p.import_wh >= this->prev_phase_[i])
          root["power_w" + suffix] = round_to((p.import_wh - this->prev_phase_[i]) * 3600.0 / dts, 10);
        else
          root["power_w" + suffix] = nullptr;
      }
    });

    this->have_prev_ = true;
    this->prev_ts_ = ts;
    for (int i = 0; i < MAX_CLAMPS; i++) {
      this->prev_phase_active_[i] = in[i];
      if (in[i])
        this->prev_phase_[i] = this->clamps_[i].import_wh;
    }
    if (!this->publish(this->topic_telemetry_, payload, 1, false))
      ESP_LOGW(TAG, "Report for %lld not sent: not connected", (long long) ts);
    this->save();
  }

  void report(int64_t ts) {
    this->last_slot_ = ts;
    if (this->channels_) {
      this->report_channels(ts);
      return;
    }
    double total = 0;
    for (int i = 0; i < PHASES; i++)
      total += this->clamps_[i].import_wh;

    bool counts = this->have_prev_ && ts > this->prev_ts_;
    double dts = (double) (ts - this->prev_ts_);

    std::string payload = esphome::json::build_json([&](JsonObject root) {
      root["v"] = 1;
      root["ts"] = ts;
      root["energy_import_wh"] = round_to(total, 1000);
      root["energy_export_wh"] = 0;
      if (counts && total >= this->prev_total_)
        root["power_w"] = round_to((total - this->prev_total_) * 3600.0 / dts, 10);
      else
        root["power_w"] = nullptr;
      for (int i = 0; i < PHASES; i++) {
        const Clamp &p = this->clamps_[i];
        if (!p.active)
          continue;
        std::string n = std::to_string(i + 1);
        root["energy_import_wh_l" + n] = round_to(p.import_wh, 1000);
        root["energy_export_wh_l" + n] = 0;
        if (counts && this->prev_phase_active_[i] && p.import_wh >= this->prev_phase_[i])
          root["power_w_l" + n] = round_to((p.import_wh - this->prev_phase_[i]) * 3600.0 / dts, 10);
        else
          root["power_w_l" + n] = nullptr;
      }
    });

    // The previous report is the last one taken, whether or not it reached the broker.
    this->have_prev_ = true;
    this->prev_ts_ = ts;
    this->prev_total_ = total;
    for (int i = 0; i < PHASES; i++) {
      this->prev_phase_[i] = this->clamps_[i].import_wh;
      this->prev_phase_active_[i] = this->clamps_[i].active;
    }
    if (!this->publish(this->topic_telemetry_, payload, 1, false))
      ESP_LOGW(TAG, "Report for %lld not sent: not connected", (long long) ts);
    this->save();
  }

  // The messages of a new connection, once it is there. Again at the next tick if one did not go.
  void greet() {
    if (!this->greeting_due_ || esphome::mqtt::global_mqtt_client == nullptr ||
        !esphome::mqtt::global_mqtt_client->is_connected())
      return;
    bool sent = true;
    if (this->start_pending_) {
      // Start: boot with valid rules, no_rules without, and no_config as well without an interval.
      sent = this->publish_state(this->has_rules() ? "boot" : "no_rules");
      if (this->interval_ == 0)
        sent = this->publish_state("no_config") && sent;
      this->start_pending_ = !sent;
    } else if (!this->last_state_.empty()) {
      // After a reconnect the last state goes out again, retained, as it was.
      ESP_LOGI(TAG, "Reconnected, republishing the last state");
      sent = this->publish(this->topic_state_, this->last_state_, 1, true);
    }
    // Not while this same start still fetches: that update has not ended.
    if (sent && this->update_.pending == 1 && !this->update_due_)
      sent = this->settle_update();
    // The info follows the start states, and the state a reconnect republishes.
    sent = this->publish_info() && sent;
    this->greeting_due_ = !sent;
  }

  // What the board is and, with channels, what each one measures. Never retained.
  bool publish_info() {
    bool synced = this->synced();
    int64_t ts = synced ? this->now() : 0;
    std::string payload = esphome::json::build_json([&](JsonObject root) {
      root["v"] = 1;
      if (synced)
        root["ts"] = ts;
      else
        root["ts"] = nullptr;
      root["model"] = MODEL;
      root["fw"] = FIRMWARE_VERSION;
      if (!this->channels_)
        return;
      for (const Clamp &p : this->clamps_) {
        if (!p.key.empty())
          root["name_" + p.key] = p.name;
      }
    });
    return this->publish(this->topic_info_, payload, 1, false);
  }

  bool publish_state(const char *reason, const std::string &id = "", const char *field = nullptr) {
    // No ts from a clock the message itself calls lost.
    bool synced = this->clock_ok() && std::strcmp(reason, "time_not_synced") != 0;
    int64_t ts = synced ? this->now() : 0;
    std::string payload = esphome::json::build_json([&](JsonObject root) {
      root["v"] = 1;
      root["reduced"] = this->reduced_;
      root["reason"] = reason;
      if (synced)
        root["ts"] = ts;
      else
        root["ts"] = nullptr;
      if (!id.empty())
        root["id"] = id;
      if (field != nullptr)
        root["field"] = field;
      if (std::strcmp(reason, "rules") == 0) {
        JsonObject rules = root["rules"].to<JsonObject>();
        for (int i = 0; i < RULE_COUNT; i++)
          rules[RULES[i].name] = this->rules_.value[i];
      }
    });
    this->last_state_ = payload;
    return this->publish(this->topic_state_, payload, 1, true);
  }

  bool publish(const std::string &topic, const std::string &payload, uint8_t qos, bool retain) {
    bool ok = esphome::mqtt::global_mqtt_client != nullptr &&
              esphome::mqtt::global_mqtt_client->publish(topic, payload, qos, retain);
    ESP_LOGI(TAG, "%s %s %s", ok ? "->" : "-x", topic.c_str(), payload.c_str());
    return ok;
  }

  std::string thing_;
  std::string topic_telemetry_, topic_state_, topic_live_, topic_info_;
  esphome::time::RealTimeClock *clock_{nullptr};
  esphome::ESPPreferenceObject pref_interval_;
  esphome::ESPPreferenceObject pref_energy_;
  esphome::ESPPreferenceObject pref_rules_;
  esphome::ESPPreferenceObject pref_day_;
  esphome::ESPPreferenceObject pref_settings_;
  esphome::ESPPreferenceObject pref_carried_;
  esphome::ESPPreferenceObject pref_update_;

  bool channels_{false};  // the form: channels, or phases
  bool begun_{false};
  bool carried_{false};  // the channels took over the phases' counters once already
  double phase_wh_[PHASES]{};  // the counters of the phases form, as read from flash
  bool phase_wh_held_[PHASES]{};
  Clamp clamps_[MAX_CLAMPS];
  uint32_t interval_{0};  // 0: none held
  int64_t last_slot_{-1};
  bool have_prev_{false};
  int64_t prev_ts_{0};
  double prev_total_{0};
  double prev_phase_[MAX_CLAMPS]{};  // per phase, or per channel
  bool prev_phase_active_[MAX_CLAMPS]{};
  int64_t watch_end_{0};
  bool start_pending_{false};
  bool greeting_due_{false};
  std::string last_state_;

  // The switch. Every time is the board's clock, in unix seconds.
  std::function<void(bool)> set_relay_;  // empty: no switch
  bool rules_held_{false};
  StoredRules rules_{};
  bool reduced_{false};
  int64_t reduced_since_{0};
  uint32_t reduced_since_ms_{0};
  double until_{0};
  int64_t last_release_{0};
  double last_heartbeat_{0};  // 0: none held
  int64_t used_day_{-1};
  int64_t used_{0};        // reduced seconds in used_day_, up to accrued_at_
  int64_t accrued_at_{0};  // while reduced, the last synced check
  int64_t day_saved_at_{0};

  // Updates.
  uint32_t build_{0};  // 0: no updater
  std::function<void(const std::string &, const std::string &)> fetch_;  // empty: the board takes no updates
  std::function<bool()> go_back_;
  StoredUpdate update_{};  // pending: an update that has not ended in updated or update_failed
  bool update_due_{false};  // accepted in this start, and not yet failed
  uint32_t update_at_ms_{0};
  std::string update_url_, update_md5_;
  uint32_t begun_ms_{0};
  bool went_back_{false};
};

inline Meter meter;

}  // namespace flexplus
