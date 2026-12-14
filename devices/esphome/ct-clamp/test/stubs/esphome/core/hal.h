#pragma once
#include <cstdint>
namespace esphome { inline uint32_t fake_millis = 1; inline uint32_t millis() { return fake_millis; } }
