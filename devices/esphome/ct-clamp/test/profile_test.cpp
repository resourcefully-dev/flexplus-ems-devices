// Runs flexplus_profile.h on this computer, against stand-ins for the ESPHome APIs it uses
// (stubs/), and checks every message it sends against the FLEX+ MQTT profile: start, config,
// reports and their averages, the live view, every command a meter without a switch gets,
// reconnect, a clock that steps back, a new interval and a restart. Run it with ./run.sh.
#include "flexplus_profile.h"
#include <iostream>
using namespace esphome;
static mqtt::Client *C = mqtt::global_mqtt_client;
static time::RealTimeClock clk;
static int failures = 0;
static size_t mark = 0;
static void expect(bool ok, const std::string &what) { std::cout << (ok ? "  ok   " : "  FAIL ") << what << "\n"; if (!ok) failures++; }
static std::vector<mqtt::Msg> since() { std::vector<mqtt::Msg> v(C->sent.begin() + mark, C->sent.end()); mark = C->sent.size(); return v; }
static void show(const std::vector<mqtt::Msg> &v) { for (auto &m : v) std::cout << "    " << m.topic << " q" << m.qos << (m.retain ? " R " : "   ") << m.payload << "\n"; }
static bool has(const mqtt::Msg &m, const std::string &s) { return m.payload.find(s) != std::string::npos; }
// Advance the clock by n seconds, sampling a 2 s clamp at `amps` and running the 1 s / 2 s ticks.
static void run(flexplus::Meter &m, int n, float amps) {
  for (int i = 0; i < n; i++) { clk.t++; fake_millis += 1000; if (clk.t % 2 == 0) { m.sample(1, amps, 230); m.live_tick(); } m.tick(); }
}
int main() {
  auto &m = flexplus::meter;
  const std::string T = "esp32-ct-0001/ems/";
  m.begin("esp32-ct-0001", &clk);
  std::cout << "Start, clock not set\n";
  m.on_connect(); auto v = since(); show(v);
  expect(v.size() == 2 && has(v[0], "\"reason\":\"no_rules\"") && has(v[1], "\"reason\":\"no_config\""), "no_rules then no_config");
  expect(v[0].topic == T + "state" && v[0].qos == 1 && v[0].retain && has(v[0], "\"ts\":null") && has(v[0], "\"v\":1,"), "state: retained, QoS 1, ts null, v integer");
  m.on_command("{\"type\":\"watch\",\"seconds\":10,\"id\":\"w0\"}"); v = since(); show(v);
  expect(v.size() == 1 && has(v[0], "time_not_synced") && has(v[0], "\"id\":\"w0\""), "watch without clock: time_not_synced");

  std::cout << "Clock set, no interval: no reports\n";
  clk.valid = true; clk.t = 1796633880 + 15;  // 15 s past a whole minute
  run(m, 120, 8.0f); v = since();
  bool tele = false; for (auto &x : v) tele |= x.topic == T + "telemetry";
  expect(!tele, "no telemetry without an interval");

  std::cout << "config 60\n";
  m.on_command("{\"type\":\"config\",\"id\":\"test-1\",\"report_interval_seconds\":60}"); v = since(); show(v);
  expect(v.size() == 1 && has(v[0], "\"reason\":\"config\"") && has(v[0], "\"id\":\"test-1\""), "config answered with id");
  run(m, 130, 8.0f); v = since();
  std::vector<mqtt::Msg> reps; for (auto &x : v) if (x.topic == T + "telemetry") reps.push_back(x);
  show(reps);
  expect(reps.size() == 2, "two reports in 130 s");
  if (reps.size() == 2) {
    expect(has(reps[0], "\"power_w\":null") && has(reps[0], "\"power_w_l1\":null"), "first report: null averages");
    expect(has(reps[1], "\"power_w\":1840") && has(reps[1], "\"power_w_l1\":1840"), "second report: 8 A x 230 V = 1840 W");
    expect(has(reps[1], "\"energy_export_wh\":0") && has(reps[1], "\"energy_export_wh_l1\":0"), "export counters 0");
    expect(reps[0].qos == 1 && !reps[0].retain, "telemetry QoS 1, not retained");
    auto p = reps[1].payload; auto ts = std::stoll(p.substr(p.find("\"ts\":") + 5));
    expect(ts % 60 == 0 && p.find("\"ts\":" + std::to_string(ts) + ",") != std::string::npos, "ts is an integer multiple of the interval");
  }

  std::cout << "watch 6 s\n";
  m.on_command("{\"type\":\"watch\",\"seconds\":6,\"id\":\"live-1\"}"); v = since();
  expect(v.empty(), "no state message for a valid watch");
  run(m, 10, 4.0f); v = since(); show(v);
  int lives = 0; for (auto &x : v) if (x.topic == T + "live") { lives++; expect(x.qos == 0 && !x.retain && has(x, "\"current_a_l1\":4") && has(x, "\"power_w\":920"), "live: QoS 0, 4 A, 920 W"); }
  expect(lives == 3, "three live messages in a 6 s watch (2 s apart)");

  std::cout << "Commands for a switch, and malformed ones\n";
  struct Case { const char *cmd; const char *want; const char *also; };
  Case cases[] = {
    {"{\"type\":\"rules\",\"id\":\"r1\",\"max_reduce_minutes\":30,\"min_gap_minutes\":5,\"daily_cap_minutes\":240,\"heartbeat_timeout_minutes\":3,\"switch_id\":0}", "\"reason\":\"rules_above_ceiling\"", "\"field\":\"switch_id\""},
    {"{\"type\":\"rules\",\"id\":\"r2\",\"max_reduce_minutes\":30,\"min_gap_minutes\":5,\"daily_cap_minutes\":\"240\",\"heartbeat_timeout_minutes\":3,\"switch_id\":99}", "\"reason\":\"bad_command\"", "\"field\":\"daily_cap_minutes\""},
    {"{\"type\":\"rules\",\"id\":\"r3\",\"max_reduce_minutes\":200,\"min_gap_minutes\":5,\"daily_cap_minutes\":240,\"heartbeat_timeout_minutes\":3,\"switch_id\":0}", "\"reason\":\"rules_above_ceiling\"", "\"field\":\"max_reduce_minutes\""},
    {"{\"type\":\"reduce\",\"id\":\"d1\",\"until\":1999999999}", "\"reason\":\"no_rules\"", "\"id\":\"d1\""},
    {"{\"type\":\"release\",\"id\":\"d2\"}", "\"reason\":\"no_rules\"", "\"id\":\"d2\""},
    {"{\"type\":\"heartbeat\",\"ts\":\"x\",\"id\":\"h1\"}", "\"reason\":\"bad_command\"", "\"id\":\"h1\""},
    {"not json", "\"reason\":\"bad_command\"", "\"ts\":"},
    {"[1,2]", "\"reason\":\"bad_command\"", "\"ts\":"},
    {"{\"type\":\"config\",\"id\":12}", "\"reason\":\"bad_command\"", "\"ts\":"},
    {"{\"type\":\"config\",\"id\":\"0123456789012345678901234567890123456789012345678901234567890123x\"}", "\"reason\":\"bad_command\"", "\"ts\":"},
    {"{\"type\":\"setpoint\",\"id\":\"s1\",\"power_w\":1000,\"until\":1999999999}", "\"reason\":\"bad_command\"", "\"id\":\"s1\""},
    {"{\"id\":\"n1\"}", "\"reason\":\"bad_command\"", "\"id\":\"n1\""},
    {"{\"type\":\"config\",\"id\":\"c61\",\"report_interval_seconds\":61}", "\"reason\":\"bad_config\"", "\"id\":\"c61\""},
    {"{\"type\":\"config\",\"id\":\"ctrue\",\"report_interval_seconds\":true}", "\"reason\":\"bad_config\"", "\"id\":\"ctrue\""},
    {"{\"type\":\"watch\",\"seconds\":0,\"id\":\"w1\"}", "\"reason\":\"bad_command\"", "\"id\":\"w1\""},
    {"{\"type\":\"watch\",\"seconds\":301,\"id\":\"w2\"}", "\"reason\":\"bad_command\"", "\"id\":\"w2\""},
    {"{\"type\":\"config\",\"id\":\"c60f\",\"report_interval_seconds\":60.0}", "\"reason\":\"config\"", "\"id\":\"c60f\""},
  };
  for (auto &c : cases) { m.on_command(c.cmd); v = since();
    bool ok = v.size() == 1 && has(v[0], c.want) && has(v[0], c.also);
    if (std::string(c.cmd).find("\"id\":") == std::string::npos || std::string(c.cmd).find("\"id\":12") != std::string::npos || std::string(c.cmd).find("123x") != std::string::npos) ok = ok && !has(v[0], "\"id\"");
    expect(ok, std::string(c.cmd).substr(0, 60) + " -> " + (v.empty() ? "nothing" : v[0].payload)); }
  m.on_command("{\"type\":\"heartbeat\",\"ts\":1796634000}"); v = since();
  expect(v.empty(), "valid heartbeat: no answer");

  std::cout << "Reconnect\n";
  C->connected = false; run(m, 61, 8.0f); v = since();
  expect(v.empty(), "nothing goes out while disconnected (report dropped)");
  C->connected = true; m.on_connect(); v = since(); show(v);
  expect(v.size() == 1 && v[0].retain && has(v[0], "\"id\":\"c60f\""), "last state republished, retained, as it was");
  run(m, 60, 8.0f); v = since(); reps.clear(); for (auto &x : v) if (x.topic == T + "telemetry") reps.push_back(x); show(reps);
  expect(reps.size() == 1 && has(reps[0], "\"power_w\":1840"), "report after a dropped one averages over the gap");

  std::cout << "Clock steps back\n";
  clk.t -= 300; run(m, 60, 8.0f); v = since(); reps.clear(); for (auto &x : v) if (x.topic == T + "telemetry") reps.push_back(x); show(reps);
  expect(reps.size() == 1 && has(reps[0], "\"power_w\":null"), "report after the clock stepped back has null averages");

  std::cout << "config 300 changes the schedule\n";
  m.on_command("{\"type\":\"config\",\"id\":\"c300\",\"report_interval_seconds\":300}"); since();
  run(m, 700, 8.0f); v = since(); reps.clear(); for (auto &x : v) if (x.topic == T + "telemetry") reps.push_back(x); show(reps);
  expect(reps.size() == 2 && has(reps[0], "\"power_w\":null") && has(reps[1], "\"power_w\":1840"), "new interval: null first, then 1840");

  std::cout << "Restart\n";
  double before = std::stod(reps.back().payload.substr(reps.back().payload.find("energy_import_wh\":") + 18));
  flexplus::Meter m2; m2.begin("esp32-ct-0001", &clk); m2.on_connect(); v = since(); show(v);
  expect(v.size() == 1 && has(v[0], "\"reason\":\"no_rules\""), "start with a stored interval: no_rules only");
  run(m2, 600, 8.0f); v = since(); reps.clear(); for (auto &x : v) if (x.topic == T + "telemetry") reps.push_back(x); show(reps);
  expect(reps.size() == 2 && has(reps[0], "\"power_w\":null"), "first report after a restart: null averages");
  if (!reps.empty()) expect(std::stod(reps[0].payload.substr(reps[0].payload.find("energy_import_wh\":") + 18)) > before, "counters carry on from flash after a restart");
  std::cout << (failures ? "FAILED: " : "All passed") << (failures ? std::to_string(failures) : "") << "\n";
  return failures != 0;
}
