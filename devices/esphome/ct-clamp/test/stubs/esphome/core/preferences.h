#pragma once
#include <map>
#include <vector>
#include <cstring>
#include <cstdint>
namespace esphome {
inline std::map<uint32_t, std::vector<uint8_t>> flash, pending;
struct ESPPreferenceObject { uint32_t key = 0;
  template<typename T> bool save(const T *v) { std::vector<uint8_t> b(sizeof(T)); memcpy(b.data(), v, sizeof(T)); pending[key] = b; return true; }
  template<typename T> bool load(T *v) { auto it = flash.find(key); if (it == flash.end() || it->second.size() != sizeof(T)) return false; memcpy(v, it->second.data(), sizeof(T)); return true; } };
struct Prefs { template<typename T> ESPPreferenceObject make_preference(uint32_t k, bool) { ESPPreferenceObject o; o.key = k; return o; }
  void sync() { for (auto &p : pending) flash[p.first] = p.second; pending.clear(); } };
inline Prefs *global_preferences = new Prefs();
}
