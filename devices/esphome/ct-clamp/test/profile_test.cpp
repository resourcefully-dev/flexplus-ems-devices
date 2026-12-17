// Runs flexplus_profile.h on this computer, against stand-ins for the ESPHome APIs it uses
// (stubs/), and checks every message it sends against the FLEX+ MQTT profile: start, config,
// reports and their averages, the live view, every command a meter without a switch gets,
// reconnect, a clock that steps back, a new interval and a restart. Then the same for a board with
// a relay: the spec's worked example, every refusal, every fallback rule, the daily count and the
// minimum gap across a restart, rules changed while reduced, a clock that is lost, goes back or
// stands still, and a relay switched by something else. Run it with ./run.sh.
#include "flexplus_profile.h"
#include <algorithm>
#include <iostream>
#include <memory>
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

// Connect as ESPHome does: it runs on_connect before its client takes messages, and the ticks go on after.
static void connect(flexplus::Meter &m) { C->connected = false; m.on_connect(); C->connected = true; m.tick(); }

// A relay as ESPHome's switch is one: it tells the meter of every change, and only of a change.
struct Relay {
  flexplus::Meter *meter = nullptr;
  bool on = false;
  int pulses = 0;  // how often it turned on
  void write(bool to) { if (to == on) return; on = to; pulses += to; meter->switch_changed(to); }
};
// A board with a relay, started on what is in flash, connected, its clock at t (0: not set).
struct Board {
  flexplus::Meter m;
  Relay relay;
  explicit Board(time_t t, bool begin_first = true) {
    clk.valid = t != 0; if (t) clk.t = t;
    relay.meter = &m;
    if (begin_first) m.begin("acme-em-0042", &clk);
    m.set_switch([this](bool on) { relay.write(on); });
    if (!begin_first) m.begin("acme-em-0042", &clk);
    connect(m);
  }
  std::vector<mqtt::Msg> cmd(const std::string &payload) { since(); m.on_command(payload); return since(); }
  void beat() { m.on_command("{\"type\":\"heartbeat\",\"ts\":" + std::to_string(clk.t) + "}"); }
  std::vector<mqtt::Msg> reduce(int seconds) { return cmd("{\"type\":\"reduce\",\"id\":\"red\",\"until\":" + std::to_string(clk.t + seconds) + "}"); }
  std::vector<mqtt::Msg> rules(int max, int gap, int cap, int timeout) {
    return cmd("{\"type\":\"rules\",\"id\":\"rul\",\"max_reduce_minutes\":" + std::to_string(max) + ",\"min_gap_minutes\":" + std::to_string(gap) +
               ",\"daily_cap_minutes\":" + std::to_string(cap) + ",\"heartbeat_timeout_minutes\":" + std::to_string(timeout) + ",\"switch_id\":0}"); }
  // Seconds until the board next sends a state message by itself, at most n; with a heartbeat every minute or none.
  int wait(int n, bool beats, std::vector<mqtt::Msg> &v) {
    since();
    for (int i = 1; i <= n; i++) {
      run(m, 1, 1.0f); v = since();
      v.erase(std::remove_if(v.begin(), v.end(), [](auto &x) { return x.topic != "acme-em-0042/ems/state"; }), v.end());
      if (!v.empty()) return i;
      if (beats && i % 60 == 0) beat();
    }
    return -1;
  }
};
static bool is(const std::vector<mqtt::Msg> &v, const std::string &payload) { return v.size() == 1 && v[0].payload == payload && v[0].retain && v[0].qos == 1; }
// One state message with this reason and position; with the id, or without any for "".
static bool says(const std::vector<mqtt::Msg> &v, const std::string &reason, bool reduced, const std::string &id) {
  return v.size() == 1 && has(v[0], "\"reason\":\"" + reason + "\"") && has(v[0], reduced ? "\"reduced\":true" : "\"reduced\":false") &&
         (id.empty() ? !has(v[0], "\"id\"") : has(v[0], "\"id\":\"" + id + "\"")); }
static void wipe() { flash.clear(); pending.clear(); since(); }

static void switch_tests() {
  std::vector<mqtt::Msg> v;
  const time_t NOON = 1796644800;  // 2026-12-07 12:00 UTC
  std::cout << "With a relay: the spec's worked example\n";
  {
    wipe(); Board b(1796633862); v = since(); show(v);
    expect(v.size() == 2 && v[0].payload == R"({"v":1,"reduced":false,"reason":"no_rules","ts":1796633862})" && v[1].payload == R"({"v":1,"reduced":false,"reason":"no_config","ts":1796633862})", "08:57:42 fresh start: no_rules, no_config");
    auto until = [&](time_t t) { run(b.m, t - clk.t, 1.0f); since(); };
    until(1796633910);
    expect(is(b.cmd(R"({"type":"config","id":"6f1c2a4e-8b3d-4c5f-9e7a-0d1b2c3d4e5f","report_interval_seconds":300})"), R"({"v":1,"reduced":false,"reason":"config","ts":1796633910,"id":"6f1c2a4e-8b3d-4c5f-9e7a-0d1b2c3d4e5f"})"), "08:58:30 config");
    until(1796634320);
    v = b.cmd(R"({"type":"rules","id":"0b6f3c2e-5d1a-4e8f-9a7b-1c2d3e4f5a60","max_reduce_minutes":30,"min_gap_minutes":15,"daily_cap_minutes":240,"heartbeat_timeout_minutes":3,"switch_id":0})"); show(v);
    expect(is(v, R"({"v":1,"reduced":false,"reason":"rules","ts":1796634320,"id":"0b6f3c2e-5d1a-4e8f-9a7b-1c2d3e4f5a60","rules":{"max_reduce_minutes":30,"min_gap_minutes":15,"daily_cap_minutes":240,"heartbeat_timeout_minutes":3,"switch_id":0}})"), "09:05:20 rules, with the five values in force as integers");
    until(1796634360);
    expect(b.cmd(R"({"type":"heartbeat","ts":1796634360,"id":"hb"})").empty(), "09:06:00 heartbeat: no answer, also with an id");
    until(1796634361);
    v = b.cmd(R"({"type":"reduce","id":"a3e9d7c1-2b4f-4a6e-8c0d-9f1e2d3c4b5a","until":1796635260})"); show(v);
    expect(is(v, R"({"v":1,"reduced":true,"reason":"reduce","ts":1796634361,"id":"a3e9d7c1-2b4f-4a6e-8c0d-9f1e2d3c4b5a"})") && b.relay.on, "09:06:01 reduce: relay on");
    until(1796634420); b.beat(); until(1796634480); b.beat();
    b.wait(400, false, v); show(v);
    expect(says(v, "heartbeat_timeout", false, "") && clk.t == 1796634661 && !b.relay.on, "heartbeats stop: released at 09:11:01, the first second past the timeout");
    until(1796634961); b.beat();
    v = b.cmd(R"({"type":"reduce","id":"c7d5b3a1-9e8f-4d2c-b1a0-5e6f7a8b9c0d","until":1796635860})"); show(v);
    expect(is(v, R"({"v":1,"reduced":false,"reason":"min_gap","ts":1796634961,"id":"c7d5b3a1-9e8f-4d2c-b1a0-5e6f7a8b9c0d"})") && !b.relay.on, "09:16:01 reduce: min_gap, relay stays off");
  }

  std::cout << "Rules\n";
  {
    wipe(); Board b(NOON); since();
    expect(says(b.reduce(60), "no_rules", false, "red") && says(b.cmd(R"({"type":"release","id":"rel"})"), "no_rules", false, "rel"), "reduce and release without rules: no_rules");
    struct Case { const char *max, *gap, *cap, *timeout, *sw, *reason, *field; };
    Case cases[] = {
      {"0", "5", "240", "3", "0", "rules_above_ceiling", "max_reduce_minutes"}, {"121", "5", "240", "3", "0", "rules_above_ceiling", "max_reduce_minutes"},
      {"30", "4", "240", "3", "0", "rules_above_ceiling", "min_gap_minutes"},   {"30", "1e12", "240", "3", "0", "rules_above_ceiling", "min_gap_minutes"},
      {"30", "5", "0", "3", "0", "rules_above_ceiling", "daily_cap_minutes"},   {"30", "5", "481", "3", "0", "rules_above_ceiling", "daily_cap_minutes"},
      {"30", "5", "240", "1", "0", "rules_above_ceiling", "heartbeat_timeout_minutes"}, {"30", "5", "240", "16", "0", "rules_above_ceiling", "heartbeat_timeout_minutes"},
      {"30", "5", "240", "3", "1", "rules_above_ceiling", "switch_id"},         {"30", "5", "240", "3", "-1", "rules_above_ceiling", "switch_id"},
      {"30.5", "5", "240", "3", "0", "bad_command", "max_reduce_minutes"},      {"30", "5", "\"240\"", "3", "99", "bad_command", "daily_cap_minutes"},
      {"30", "5", "240", "null", "0", "bad_command", "heartbeat_timeout_minutes"}, {"200", "5", "240", "3", "true", "rules_above_ceiling", "max_reduce_minutes"},
      {"30", "5", "240", "3", "true", "bad_command", "switch_id"},
    };
    for (auto &c : cases) {
      v = b.cmd(std::string("{\"type\":\"rules\",\"id\":\"r\",\"max_reduce_minutes\":") + c.max + ",\"min_gap_minutes\":" + c.gap + ",\"daily_cap_minutes\":" + c.cap + ",\"heartbeat_timeout_minutes\":" + c.timeout + ",\"switch_id\":" + c.sw + "}");
      expect(says(v, c.reason, false, "r") && has(v[0], std::string("\"field\":\"") + c.field + "\"") && !has(v[0], "\"rules\":"), std::string(c.max) + " " + c.gap + " " + c.cap + " " + c.timeout + " " + c.sw + " -> " + c.reason + " " + c.field);
    }
    expect(says(b.reduce(60), "no_rules", false, "red"), "refused rules leave the board without rules");
    v = b.cmd(R"({"type":"rules","id":"r","max_reduce_minutes":120.0,"min_gap_minutes":5.0,"daily_cap_minutes":480,"heartbeat_timeout_minutes":15,"switch_id":0.0,"extra":1})"); show(v);
    expect(says(v, "rules", false, "r") && has(v[0], R"("rules":{"max_reduce_minutes":120,"min_gap_minutes":5,"daily_cap_minutes":480,"heartbeat_timeout_minutes":15,"switch_id":0})"), "the widest rules, sent as 120.0, come back as integers");
    b.rules(30, 5, 481, 3); b.beat(); b.reduce(7000); int n = b.wait(8000, true, v);
    expect(n == 7000 && says(v, "until_passed", false, ""), "refused rules leave the old ones in force: a 7000 s reduction runs to its end");
  }

  std::cout << "What a reduce is refused for, in order\n";
  {
    wipe(); Board b(0); since();
    expect(says(b.rules(10, 5, 15, 3), "rules", false, "rul"), "rules are taken without a clock");
    b.m.on_command(R"({"type":"heartbeat","ts":1796644800})");
    v = b.cmd(R"({"type":"reduce","id":"red","until":"x"})"); expect(says(v, "time_not_synced", false, "red") && has(v[0], "\"ts\":null"), "1. no clock, before a bad until: time_not_synced");
    clk.valid = true; clk.t = NOON;
    bool bad = true; for (const char *u : {"", ",\"until\":\"1796649999\"", ",\"until\":null", ",\"until\":true", ",\"until\":1796644800", ",\"until\":1796644799"}) bad &= says(b.cmd(std::string("{\"type\":\"reduce\",\"id\":\"red\"") + u + "}"), "bad_until", false, "red");
    expect(bad, "2. until missing, no number or not later than now, before the heartbeat: bad_until");
    expect(says(b.reduce(300), "no_heartbeat", false, "red"), "3. no heartbeat held, and one sent without a clock did not count: no_heartbeat");
    b.m.on_command(R"({"type":"heartbeat","ts":1896644800})"); run(b.m, 181, 1.0f);
    expect(says(b.reduce(300), "no_heartbeat", false, "red"), "3. a heartbeat from the future counts from now, and is lost after 181 s");
    b.beat(); run(b.m, 180, 1.0f);
    expect(says(b.reduce(3600), "reduce", true, "red") && b.relay.on, "a heartbeat of exactly 180 s ago still counts: reduce");
    time_t start = clk.t; b.beat(); run(b.m, 170, 1.0f); b.beat(); run(b.m, 170, 1.0f); b.beat(); run(b.m, 170, 1.0f); b.beat(); run(b.m, 89, 1.0f); since();
    clk.t = start + 600; expect(says(b.reduce(300), "max_duration", true, "red") && b.relay.on, "4. an extension at the longest reduction: max_duration, still reduced");
    b.wait(5, false, v); expect(says(v, "max_duration", false, "") && !b.relay.on, "   and the next check releases");
    run(b.m, 298, 1.0f); b.beat(); since(); expect(says(b.reduce(300), "min_gap", false, "red"), "5. 299 s after the end: min_gap");
    run(b.m, 2, 1.0f); since(); expect(says(b.reduce(600), "reduce", true, "red"), "   a reduce after the 5 minutes: reduce");
    int n = b.wait(400, true, v); expect(says(v, "daily_cap", false, "") && (n == 299 || n == 300), "the daily cap of 15 minutes releases after the 5 left (" + std::to_string(n) + " s)");
    run(b.m, 301, 1.0f); b.beat(); since(); expect(says(b.reduce(60), "daily_cap", false, "red") && !b.relay.on, "6. the cap is used up: daily_cap");
    clk.t = NOON + 43200; b.beat(); expect(says(b.reduce(60), "reduce", true, "red"), "   the next UTC day starts from zero: reduce");
  }

  std::cout << "Fallback\n";
  {
    auto board = [&](int max, int cap, int timeout, time_t t = NOON) { wipe(); auto b = std::make_unique<Board>(t); b->rules(max, 5, cap, timeout); b->beat(); return b; };
    auto b = board(30, 240, 3); b->reduce(90);
    int n = b->wait(200, true, v); show(v); expect(n == 90 && says(v, "until_passed", false, "") && !b->relay.on, "until_passed after 90 s");
    b = board(30, 240, 3); b->reduce(90); run(b->m, 30, 1.0f); b->reduce(200); expect(b->relay.pulses == 1, "an extension does not switch the relay again");
    n = b->wait(400, true, v); expect(n == 200 && says(v, "until_passed", false, ""), "a later reduce moves the end later");
    b = board(30, 240, 3); b->reduce(900); run(b->m, 30, 1.0f); b->reduce(20); n = b->wait(400, true, v); expect(n == 20 && says(v, "until_passed", false, ""), "or earlier");
    b = board(2, 240, 3); b->reduce(100); run(b->m, 60, 1.0f); b->beat(); b->reduce(3000); n = b->wait(400, true, v); expect(n == 60 && says(v, "max_duration", false, ""), "max_duration counts from the start, extensions included");
    b = board(30, 2, 3); b->reduce(1000); n = b->wait(400, true, v); expect(n == 120 && says(v, "daily_cap", false, ""), "daily_cap after 2 minutes");
    b = board(30, 2, 3, NOON + 43200 - 100); b->reduce(1000); n = b->wait(600, true, v); expect(n == 220 && says(v, "daily_cap", false, ""), "daily_cap over midnight UTC: 100 s of the old day, 120 s of the new");
    b = board(30, 240, 2); b->reduce(1000); n = b->wait(400, false, v); expect(n == 121 && says(v, "heartbeat_timeout", false, ""), "heartbeat_timeout once more than 2 minutes old");
    // Several rules at once: the clock jumps past all of them between two checks.
    b = board(3, 3, 2); b->reduce(60); clk.t += 1000; b->wait(1, false, v); expect(says(v, "heartbeat_timeout", false, ""), "several at once: heartbeat_timeout first");
    b = board(3, 3, 2); b->reduce(60); clk.t += 1000; b->beat(); b->wait(1, false, v); expect(says(v, "max_duration", false, ""), "then max_duration");
    b = board(120, 3, 2); b->reduce(60); clk.t += 1000; b->beat(); b->wait(1, false, v); expect(says(v, "daily_cap", false, ""), "then daily_cap, then until_passed");
    b = board(30, 240, 3); b->reduce(600); run(b->m, 10, 1.0f);
    v = b->cmd(R"({"type":"release","id":"rel"})"); expect(says(v, "release", false, "rel") && !b->relay.on, "release");
    v = b->cmd(R"({"type":"release","id":"rel"})"); expect(says(v, "release", false, "rel"), "release while released: release");
    run(b->m, 290, 1.0f); since(); b->beat(); expect(says(b->reduce(60), "min_gap", false, "red"), "a release while released does not move the minimum gap");
    run(b->m, 10, 1.0f); expect(says(b->reduce(60), "reduce", true, "red"), "which ends 5 minutes after the first");
  }

  std::cout << "Rules changed while reduced\n";
  {
    wipe(); Board b(NOON); b.rules(30, 5, 240, 3); b.beat(); b.reduce(1500); run(b.m, 100, 1.0f);
    v = b.rules(20, 5, 240, 3); expect(says(v, "rules", true, "rul") && b.relay.on, "the reduction goes on under rules that allow it");
    run(b.m, 30, 1.0f); b.beat(); run(b.m, 100, 1.0f); b.beat();
    v = b.rules(2, 5, 240, 3); expect(says(v, "rules", true, "rul"), "rules that forbid it are answered first");
    int n = b.wait(10, false, v); expect(n == 1 && says(v, "max_duration", false, "") && !b.relay.on, "and the next check releases with that rule's reason");
  }

  std::cout << "The clock is lost while reduced\n";
  {
    wipe(); Board b(NOON); b.rules(30, 5, 240, 3); b.beat(); b.reduce(600); run(b.m, 100, 1.0f); since();
    clk.valid = false; b.m.tick(); v = since(); show(v);
    expect(is(v, R"({"v":1,"reduced":false,"reason":"time_not_synced","ts":null})") && !b.relay.on, "released at once: time_not_synced, ts null, no id");
    clk.t += 50; b.m.tick(); expect(since().empty() && says(b.cmd(R"({"type":"release","id":"rel"})"), "release", false, "rel"), "then silence; release still answers");
    clk.valid = true; clk.t = NOON + 100 + 299; b.beat(); expect(says(b.reduce(60), "min_gap", false, "red"), "the gap counts from the last synced check: refused 299 s after it");
    clk.t++; expect(says(b.reduce(60), "reduce", true, "red"), "and allowed at 300 s");
  }

  std::cout << "The clock goes back while reduced\n";
  {
    auto start = [](Board &b) { b.rules(30, 5, 240, 3); b.beat(); b.reduce(600); run(b.m, 100, 1.0f); since(); };
    for (int back : {1, 5}) {
      wipe(); Board b(NOON); start(b); clk.t -= back; b.m.tick();
      expect(since().empty() && b.relay.on, std::to_string(back) + " s back is a correction: the reduction goes on");
      int n = b.wait(600, true, v); expect(n == 500 + back && says(v, "until_passed", false, ""), "to its until on the corrected clock");
    }
    wipe(); Board k(NOON); k.rules(30, 5, 3, 3); k.beat(); k.reduce(1000); run(k.m, 100, 1.0f); clk.t -= 5; int left = k.wait(400, true, v);
    expect(left == 85 && says(v, "daily_cap", false, ""), "and the daily count adds nothing for the 5 s the clock repeats");
    wipe(); Board b(NOON); start(b); clk.t -= 3; b.m.tick(); clk.t -= 3; b.m.tick(); expect(says(since(), "time_not_synced", false, ""), "two steps of 3 s are 6 s behind the last check: released");
    wipe(); Board e(NOON); start(e); clk.t -= 6; e.m.tick(); v = since(); show(v);
    expect(is(v, R"({"v":1,"reduced":false,"reason":"time_not_synced","ts":null})") && !e.relay.on, "6 s back: released as on a lost clock");
    run(e.m, 299, 1.0f); e.beat(); since(); expect(says(e.reduce(60), "min_gap", false, "red"), "the gap counts from there: refused after 299 s");
    run(e.m, 1, 1.0f); since(); expect(says(e.reduce(60), "reduce", true, "red"), "and allowed after 300 s");
    wipe(); Board c(NOON); start(c); clk.t -= 3600;
    v = c.reduce(600); show(v); expect(says(v, "time_not_synced", true, "red") && has(v[0], "\"ts\":null"), "a reduce before the next check does not extend it: time_not_synced");
    c.m.tick(); expect(says(since(), "time_not_synced", false, "") && !c.relay.on, "nor hide the step from that check");
    wipe(); Board d(NOON); start(d); clk.t -= 3600;
    expect(says(d.cmd(R"({"type":"release","id":"rel"})"), "release", false, "rel") && !d.relay.on, "a release before the next check is carried out");
    d.beat(); expect(says(d.reduce(60), "min_gap", false, "red"), "and a reduce right after it is refused");
  }

  std::cout << "The clock stands still while reduced\n";
  {
    auto idle = [](Board &b, int n) { for (int i = 0; i < n; i++) { fake_millis += 1000; b.m.tick(); } };  // seconds the clock does not see
    wipe(); fake_millis = UINT32_MAX - 30000; Board b(NOON); b.rules(2, 5, 240, 3); b.beat(); b.reduce(3000);
    idle(b, 119); expect(since().empty() && b.relay.on, "119 s by the board's own counter, which wraps on the way: still reduced");
    idle(b, 1); v = since(); show(v); expect(says(v, "max_duration", false, "") && !b.relay.on, "120 s by it: max_duration");
    wipe(); Board c(NOON); c.rules(2, 5, 240, 3); c.beat(); c.reduce(3000); fake_millis += 120000;
    expect(says(c.reduce(3000), "max_duration", true, "red"), "an extension at that point: max_duration");
    wipe(); Board d(NOON); d.rules(30, 5, 240, 3); d.beat(); d.reduce(1500); idle(d, 200); d.rules(3, 5, 240, 3); idle(d, 1);
    expect(says(since(), "max_duration", false, ""), "it follows the rules in force");
  }

  std::cout << "The clock goes back while released\n";
  {
    wipe(); Board b(NOON); b.rules(30, 5, 240, 3); b.beat(); clk.t -= 3600;
    expect(says(b.reduce(1500), "no_heartbeat", false, "red"), "a heartbeat held from before is dropped: no_heartbeat");
    b.beat(); expect(says(b.reduce(1500), "reduce", true, "red"), "until a new one arrives");
    int n = b.wait(1600, false, v); expect(n == 181 && says(v, "heartbeat_timeout", false, ""), "which is lost after 181 s");
    wipe(); Board c(NOON); c.rules(30, 5, 240, 3); c.beat(); clk.t -= 3600; c.beat();
    expect(says(c.reduce(60), "reduce", true, "red"), "a heartbeat right after the step counts, before any check");
    wipe(); Board d(NOON); d.rules(30, 5, 240, 3); d.beat(); clk.t -= 5; d.m.tick();
    expect(says(d.reduce(60), "reduce", true, "red"), "5 s back keeps it");
    wipe(); Board e(NOON); e.rules(30, 5, 240, 3); e.beat(); clk.t -= 3600; e.m.tick(); clk.t += 3600;
    expect(says(e.reduce(60), "no_heartbeat", false, "red"), "dropped for good, also when the clock comes back");
  }

  std::cout << "The clock jumps ahead while reduced, and is corrected\n";
  {
    const time_t MIDNIGHT = NOON + 43200, YEARS = 315360000;
    auto jump = [](Board &b, time_t to) { b.rules(30, 5, 3, 3); b.beat(); b.reduce(600); run(b.m, 50, 1.0f); since(); clk.t = to; b.m.tick(); };
    auto gap = [&](Board &b, const std::string &what) {
      b.beat(); expect(says(b.reduce(60), "min_gap", false, "red"), what + "min_gap");
      run(b.m, 299, 1.0f); b.beat(); since(); expect(says(b.reduce(60), "min_gap", false, "red"), what + "for one whole gap");
      run(b.m, 1, 1.0f); since(); expect(says(b.reduce(600), "reduce", true, "red"), what + "and then a reduce works"); };
    { wipe(); Board b(NOON); jump(b, MIDNIGHT + YEARS + 60); v = since(); show(v); expect(says(v, "heartbeat_timeout", false, "") && !b.relay.on, "released at once");
      clk.t = NOON + 100; gap(b, "corrected, a reduce before any check: ");
      int n = b.wait(400, true, v); expect(n == 120 && says(v, "daily_cap", false, ""), "with the count kept: 60 of the 180 s used"); }
    { wipe(); { Board b(NOON); jump(b, MIDNIGHT + YEARS + 60); pending.clear(); } Board b(NOON + 100); b.m.tick(); gap(b, "after a restart: "); }
    { wipe(); { Board b(NOON); jump(b, MIDNIGHT + YEARS + 60); clk.t = NOON + 100; b.m.tick(); pending.clear(); }
      Board b(NOON + 400); b.beat(); expect(says(b.reduce(60), "reduce", true, "red"), "what was corrected is stored: no second gap after a restart"); }
    { wipe(); Board b(NOON); jump(b, NOON + YEARS); clk.t = NOON + 100; b.m.tick(); run(b.m, 300, 1.0f); b.beat(); since();
      expect(says(b.reduce(60), "daily_cap", false, "red"), "a count the jump filled stays today: daily_cap");
      clk.t = MIDNIGHT; b.beat(); since(); expect(says(b.reduce(600), "reduce", true, "red"), "and is zero tomorrow");
      int n = b.wait(400, true, v); expect(n == 180 && says(v, "daily_cap", false, ""), "with the whole cap"); }
    flexplus::StoredDay later{MIDNIGHT / 86400 + 5, 180, NOON - 1000}; wipe();
    auto pref = global_preferences->make_preference<flexplus::StoredDay>(fnv1_hash("flexplus_day"), true); pref.save(&later); global_preferences->sync();
    { Board b(NOON); b.rules(30, 5, 3, 3); b.beat(); expect(says(b.reduce(60), "daily_cap", false, "red"), "a later day read from flash: its count holds today"); }
    { Board b(MIDNIGHT); b.beat(); since(); expect(says(b.reduce(60), "reduce", true, "red"), "and is zero tomorrow, also across a restart"); }
    // An ordinary midnight changes nothing about the gap.
    wipe(); { Board b(MIDNIGHT - 100); b.rules(30, 5, 240, 3); b.beat(); b.reduce(40); run(b.m, 339, 1.0f); b.beat(); expect(says(b.reduce(60), "min_gap", false, "red"), "an end before an ordinary midnight keeps its gap");
      run(b.m, 1, 1.0f); since(); expect(says(b.reduce(60), "reduce", true, "red"), "and no more than that"); }
  }

  std::cout << "The relay switched by something else\n";
  {
    wipe(); Board b(NOON); since(); b.relay.write(true); expect(!b.relay.on && since().empty(), "turned on without rules: off again, no message");
    b.rules(30, 5, 240, 3); b.relay.write(true); expect(!b.relay.on && has(C->sent.back(), "\"reason\":\"rules\""), "turned on with rules: off again, no message"); since();
    b.beat(); b.reduce(600); run(b.m, 20, 1.0f); since();
    b.relay.write(false); v = since(); show(v); expect(says(v, "switch_off", false, "") && !b.relay.on, "turned off while reduced: switch_off");
    b.wait(700, true, v); expect(v.empty(), "and nothing more at the old until");
    wipe(); Board c(NOON); c.rules(30, 5, 240, 3); c.beat(); c.reduce(600); run(c.m, 20, 1.0f); c.relay.write(false); since();
    run(c.m, 299, 1.0f); c.beat(); expect(says(c.reduce(60), "min_gap", false, "red"), "the minimum gap counts from the switch-off");
  }

  std::cout << "Restarts\n";
  {
    wipe(); { Board b(NOON); b.rules(30, 5, 3, 3); b.beat(); b.reduce(60); b.wait(100, true, v); run(b.m, 30, 1.0f); pending.clear(); }
    since(); { Board b(clk.t); v = since(); show(v); expect(v.size() == 2 && has(v[0], "\"reason\":\"boot\"") && has(v[1], "no_config"), "valid rules, no interval: boot and no_config");
      expect(b.relay.pulses == 0 && !b.relay.on, "the relay stays off");
      expect(says(b.reduce(60), "no_heartbeat", false, "red"), "the heartbeat is not kept: no_heartbeat");
      b.beat(); expect(says(b.reduce(60), "min_gap", false, "red"), "the minimum gap is");
      run(b.m, 270, 1.0f); b.beat(); since(); expect(says(b.reduce(600), "reduce", true, "red"), "and over after 5 minutes");
      int n = b.wait(400, true, v); expect(n == 120 && says(v, "daily_cap", false, ""), "the daily count is kept: 2 of the 3 minutes left"); }
    // A power cut 100 s into a reduction: the last write was at 60 s.
    wipe(); { Board b(NOON); b.rules(30, 5, 3, 3); b.beat(); b.reduce(600); run(b.m, 60, 1.0f); b.beat(); run(b.m, 40, 1.0f); pending.clear(); }
    { Board b(NOON + 60 + 299, false); b.m.on_command(R"({"type":"config","id":"c","report_interval_seconds":60})"); b.beat();
      expect(says(b.reduce(600), "min_gap", false, "red"), "cut off while reduced: the gap counts from the last write, at 60 s");
      clk.t++; b.beat(); expect(says(b.reduce(600), "reduce", true, "red"), "299 s after it min_gap, 300 s after it reduce");
      int n = b.wait(400, true, v); expect(n == 120 && says(v, "daily_cap", false, ""), "and 60 s of it counted"); }
    { since(); Board b(NOON + 43200 + 600); v = since(); expect(v.size() == 2 && says({v[0]}, "boot", false, "") && v[1].topic == "acme-em-0042/ems/telemetry", "rules and interval held: boot only, then the report of this minute");
      b.beat(); b.reduce(600); int n = b.wait(400, true, v); expect(n == 180 && says(v, "daily_cap", false, ""), "a count of an earlier day is zero"); }
    // Reset right after the relay moved.
    wipe(); { Board b(NOON); b.rules(30, 5, 240, 3); b.beat(); b.reduce(600); pending.clear(); }
    { Board b(NOON + 10); b.beat(); expect(says(b.reduce(60), "min_gap", false, "red"), "reset in the first second of a reduction: the gap holds"); }
    // A clean restart (new firmware) stores the reduction up to then.
    wipe(); { Board b(NOON); b.rules(30, 5, 240, 3); b.beat(); b.reduce(600); run(b.m, 50, 1.0f); b.m.save(); }
    { Board b(NOON + 50 + 299); b.beat(); expect(says(b.reduce(60), "min_gap", false, "red"), "a clean restart stores the reduction up to it"); }
    // Rules in flash that fail the checks.
    flexplus::StoredRules bad{{30, 5, 481, 3, 0}}; wipe(); auto pref = global_preferences->make_preference<flexplus::StoredRules>(fnv1_hash("flexplus_rules"), true); pref.save(&bad); global_preferences->sync();
    { Board b(NOON); v = since(); expect(v.size() == 2 && has(v[0], "\"reason\":\"no_rules\""), "stored rules above a ceiling count as none"); }
    // The same flash without the relay: the rules are not the board's any more.
    wipe(); { Board b(NOON); b.rules(30, 5, 240, 3); } since();
    { flexplus::Meter m; m.begin("acme-em-0042", &clk); connect(m); v = since(); expect(has(v[0], "\"reason\":\"no_rules\""), "flashed again without the relay: no_rules");
      m.on_command(R"({"type":"reduce","id":"red","until":1999999999})"); expect(says(since(), "no_rules", false, "red"), "and reduce is answered no_rules"); }
  }

  std::cout << "Released while disconnected\n";
  {
    wipe(); Board b(NOON); b.rules(30, 5, 240, 3); b.beat(); b.reduce(60); since();
    C->connected = false; run(b.m, 70, 1.0f); expect(since().empty() && !b.relay.on, "the relay turns off at until without the broker");
    connect(b.m); v = since(); show(v);
    expect(says(v, "until_passed", false, "") && has(v[0], "\"ts\":" + std::to_string(NOON + 60)), "and the reconnect tells FLEX+, with the time it happened");
  }
}

int main() {
  auto &m = flexplus::meter;
  const std::string T = "esp32-ct-0001/ems/";
  m.begin("esp32-ct-0001", &clk);
  std::cout << "Start, clock not set\n";
  // As ESPHome connects: nothing goes out from on_connect itself, and nothing is lost.
  C->connected = false; m.on_connect(); m.tick(); expect(since().empty(), "nothing is sent before the client is connected");
  C->connected = true; m.tick(); auto v = since(); show(v);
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
  connect(m); v = since(); show(v);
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
  flexplus::Meter m2; m2.begin("esp32-ct-0001", &clk); connect(m2); v = since(); show(v);
  expect(v.size() == 1 && has(v[0], "\"reason\":\"no_rules\""), "start with a stored interval: no_rules only");
  run(m2, 600, 8.0f); v = since(); reps.clear(); for (auto &x : v) if (x.topic == T + "telemetry") reps.push_back(x); show(reps);
  expect(reps.size() == 2 && has(reps[0], "\"power_w\":null"), "first report after a restart: null averages");
  if (!reps.empty()) expect(std::stod(reps[0].payload.substr(reps[0].payload.find("energy_import_wh\":") + 18)) > before, "counters carry on from flash after a restart");
  switch_tests();
  std::cout << (failures ? "FAILED: " : "All passed") << (failures ? std::to_string(failures) : "") << "\n";
  return failures != 0;
}
