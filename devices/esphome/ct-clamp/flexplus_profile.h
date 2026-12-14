// The FLEX+ MQTT profile, version 1, for an ESPHome board with one to three CT clamps.
//
// The board is a meter without a switch (spec/meters-and-switches.md, "A device without a
// switch"). It reports energy counters and average power on a fixed clock, serves the live view
// and answers every command. The YAML only feeds it clamp readings and passes it MQTT events:
//
//   flexplus::meter.begin("<thing>", id(sntp_time));   on boot
//   flexplus::meter.sample(<phase>, <amps>, <volts>);  on every clamp reading
//   flexplus::meter.on_connect();                      on every MQTT (re)connect
//   flexplus::meter.on_command(x);                     on every message on <thing>/ems/cmd
//   flexplus::meter.tick();                            every second
//   flexplus::meter.live_tick();                       every two seconds
//   flexplus::meter.save();                            on shutdown
//
// A CT clamp measures the size of the current and not its direction, so the board counts every
// watt as import and its export counter stays 0. Power is the current times a nominal voltage.

#pragma once

#include <cmath>
#include <cstdint>
#include <cstring>
#include <string>

#include "esphome/components/json/json_util.h"
#include "esphome/components/mqtt/mqtt_client.h"
#include "esphome/components/time/real_time_clock.h"
#include "esphome/core/hal.h"
#include "esphome/core/helpers.h"
#include "esphome/core/log.h"
#include "esphome/core/preferences.h"

namespace flexplus {

static const char *const TAG = "flexplus";

static const int PHASES = 3;
// The reporting intervals the profile allows: whole numbers of at least 60 that divide 900.
static const uint32_t ALLOWED_INTERVALS[] = {60, 75, 90, 100, 150, 180, 225, 300, 450, 900};
// Two clamp readings further apart than this are not integrated: the board was busy or stalled.
static const uint32_t SAMPLE_GAP_MAX_MS = 30000;
// A clamp reading older than this is not shown in the live view.
static const uint32_t LIVE_MAX_AGE_MS = 10000;
static const size_t ID_MAX_LEN = 64;

struct StoredEnergy {
  double import_wh[PHASES];
};

class Meter {
 public:
  void begin(const std::string &thing, esphome::time::RealTimeClock *clock) {
    this->thing_ = thing;
    this->clock_ = clock;
    this->topic_telemetry_ = thing + "/ems/telemetry";
    this->topic_state_ = thing + "/ems/state";
    this->topic_live_ = thing + "/ems/live";

    this->pref_interval_ =
        esphome::global_preferences->make_preference<uint32_t>(esphome::fnv1_hash("flexplus_interval"), true);
    this->pref_energy_ =
        esphome::global_preferences->make_preference<StoredEnergy>(esphome::fnv1_hash("flexplus_energy"), true);

    uint32_t interval = 0;
    if (this->pref_interval_.load(&interval) && interval_allowed(interval)) {
      this->interval_ = interval;
    }
    StoredEnergy energy{};
    if (this->pref_energy_.load(&energy)) {
      for (int i = 0; i < PHASES; i++) {
        if (std::isfinite(energy.import_wh[i]) && energy.import_wh[i] >= 0)
          this->phases_[i].import_wh = energy.import_wh[i];
      }
    }
    this->start_pending_ = true;
    ESP_LOGI(TAG, "Thing %s, reporting interval %s", thing.c_str(),
             this->interval_ ? std::to_string(this->interval_).c_str() : "none yet");
  }

  // One clamp reading: the RMS current in A, and the nominal voltage that turns it into W.
  void sample(int phase, float amps, float volts) {
    if (phase < 1 || phase > PHASES)
      return;
    Phase &p = this->phases_[phase - 1];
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

  // Power now on a phase, for a sensor on the board's own web page or log. NAN when unknown.
  float power_now(int phase) const {
    if (phase < 1 || phase > PHASES)
      return NAN;
    return this->phases_[phase - 1].watts;
  }

  void on_connect() {
    if (this->start_pending_) {
      // Start: a meter without rules says no_rules, and no_config as well without an interval.
      this->start_pending_ = false;
      this->publish_state("no_rules");
      if (this->interval_ == 0)
        this->publish_state("no_config");
      return;
    }
    // After a reconnect the last state goes out again, retained, as it was.
    if (!this->last_state_.empty()) {
      ESP_LOGI(TAG, "Reconnected, republishing the last state");
      this->publish(this->topic_state_, this->last_state_, 1, true);
    }
  }

  void on_command(const std::string &payload) {
    ESP_LOGI(TAG, "<- cmd %s", payload.c_str());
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
      // Nothing to keep alive without a switch. Only a malformed heartbeat gets an answer.
      if (!cmd["ts"].is<double>())
        this->publish_state("bad_command", id);
    } else if (type == "config") {
      this->handle_config(cmd, id);
    } else if (type == "rules") {
      this->handle_rules(cmd, id);
    } else if (type == "watch") {
      this->handle_watch(cmd, id);
    } else if (type == "reduce" || type == "release") {
      this->publish_state("no_rules", id);
    } else {
      // setpoint and stop are a battery's; anything else is not a command.
      this->publish_state("bad_command", id);
    }
  }

  // Every second: take a report when the clock reaches a multiple of the reporting interval.
  void tick() {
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
    for (const Phase &p : this->phases_) {
      if (this->live_ok(p, now_ms)) {
        any = true;
        total += p.watts;
      }
    }
    if (!any)
      return;  // A device that cannot read power_w skips the message.
    std::string payload = esphome::json::build_json([&](JsonObject root) {
      root["v"] = 1;
      root["ts"] = now;
      root["power_w"] = round_to(total, 10);
      for (int i = 0; i < PHASES; i++) {
        const Phase &p = this->phases_[i];
        if (!this->live_ok(p, now_ms))
          continue;
        std::string n = std::to_string(i + 1);
        root["power_w_l" + n] = round_to(p.watts, 10);
        root["current_a_l" + n] = round_to(p.amps, 100);
      }
    });
    this->publish(this->topic_live_, payload, 0, false);
  }

  // Store the energy counters now, so a restart does not lose them.
  void save() {
    StoredEnergy energy{};
    for (int i = 0; i < PHASES; i++)
      energy.import_wh[i] = this->phases_[i].import_wh;
    this->pref_energy_.save(&energy);
    esphome::global_preferences->sync();
  }

 private:
  struct Phase {
    bool active{false};
    float amps{NAN};
    float watts{NAN};
    uint32_t last_sample_ms{0};
    double import_wh{0};
  };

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

  static double round_to(double value, double per_unit) { return std::round(value * per_unit) / per_unit; }

  bool synced() const { return this->clock_ != nullptr && this->clock_->now().is_valid(); }
  int64_t now() const { return (int64_t) this->clock_->now().timestamp; }

  bool live_ok(const Phase &p, uint32_t now_ms) const {
    return p.active && !std::isnan(p.watts) && now_ms - p.last_sample_ms <= LIVE_MAX_AGE_MS;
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
  }

  void handle_rules(JsonObject cmd, const std::string &id) {
    struct Rule {
      const char *name;
      double min;
      double max;  // < 0: no upper bound
    };
    static const Rule RULES[] = {
        {"max_reduce_minutes", 1, 120},     {"min_gap_minutes", 5, -1}, {"daily_cap_minutes", 1, 480},
        {"heartbeat_timeout_minutes", 2, 15}, {"switch_id", 0, -1},
    };
    for (const Rule &r : RULES) {
      double value;
      if (!whole(cmd[r.name], value)) {
        this->publish_state("bad_command", id, r.name);
        return;
      }
      if (value < r.min || (r.max >= 0 && value > r.max)) {
        this->publish_state("rules_above_ceiling", id, r.name);
        return;
      }
    }
    // All five are well formed, but this board has no switch for switch_id to name.
    this->publish_state("rules_above_ceiling", id, "switch_id");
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

  void report(int64_t ts) {
    this->last_slot_ = ts;
    double total = 0;
    for (const Phase &p : this->phases_)
      total += p.import_wh;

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
        const Phase &p = this->phases_[i];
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
      this->prev_phase_[i] = this->phases_[i].import_wh;
      this->prev_phase_active_[i] = this->phases_[i].active;
    }
    if (!this->publish(this->topic_telemetry_, payload, 1, false))
      ESP_LOGW(TAG, "Report for %lld not sent: not connected", (long long) ts);
    this->save();
  }

  void publish_state(const char *reason, const std::string &id = "", const char *field = nullptr) {
    bool synced = this->synced();
    int64_t ts = synced ? this->now() : 0;
    std::string payload = esphome::json::build_json([&](JsonObject root) {
      root["v"] = 1;
      root["reduced"] = false;
      root["reason"] = reason;
      if (synced)
        root["ts"] = ts;
      else
        root["ts"] = nullptr;
      if (!id.empty())
        root["id"] = id;
      if (field != nullptr)
        root["field"] = field;
    });
    this->last_state_ = payload;
    this->publish(this->topic_state_, payload, 1, true);
  }

  bool publish(const std::string &topic, const std::string &payload, uint8_t qos, bool retain) {
    bool ok = esphome::mqtt::global_mqtt_client != nullptr &&
              esphome::mqtt::global_mqtt_client->publish(topic, payload, qos, retain);
    ESP_LOGI(TAG, "%s %s %s", ok ? "->" : "-x", topic.c_str(), payload.c_str());
    return ok;
  }

  std::string thing_;
  std::string topic_telemetry_, topic_state_, topic_live_;
  esphome::time::RealTimeClock *clock_{nullptr};
  esphome::ESPPreferenceObject pref_interval_;
  esphome::ESPPreferenceObject pref_energy_;

  Phase phases_[PHASES];
  uint32_t interval_{0};  // 0: none held
  int64_t last_slot_{-1};
  bool have_prev_{false};
  int64_t prev_ts_{0};
  double prev_total_{0};
  double prev_phase_[PHASES]{};
  bool prev_phase_active_[PHASES]{};
  int64_t watch_end_{0};
  bool start_pending_{false};
  std::string last_state_;
};

inline Meter meter;

}  // namespace flexplus
