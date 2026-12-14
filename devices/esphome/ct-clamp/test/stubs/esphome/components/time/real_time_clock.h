#pragma once
#include <ctime>
namespace esphome { namespace time {
struct ESPTime { time_t timestamp; bool valid; bool is_valid() const { return valid; } };
struct RealTimeClock { time_t t = 0; bool valid = false; ESPTime now() const { return {t, valid}; } };
}}
