#pragma once
#include <string>
#include <vector>
#include <cstdint>
namespace esphome { namespace mqtt {
struct Msg { std::string topic, payload; int qos; bool retain; };
struct Client { bool connected = true; std::vector<Msg> sent;
  bool is_connected() { return connected; }
  bool publish(const std::string &t, const std::string &p, uint8_t q, bool r) { if (!connected) return false; sent.push_back({t,p,q,r}); return true; } };
inline Client *global_mqtt_client = new Client();
}}
