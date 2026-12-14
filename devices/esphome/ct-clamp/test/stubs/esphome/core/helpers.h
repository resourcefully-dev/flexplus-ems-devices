#pragma once
#include <string>
#include <cstdint>
namespace esphome { inline uint32_t fnv1_hash(const std::string &s) { uint32_t h = 2166136261u; for (char c : s) { h *= 16777619u; h ^= (uint8_t) c; } return h; } }
