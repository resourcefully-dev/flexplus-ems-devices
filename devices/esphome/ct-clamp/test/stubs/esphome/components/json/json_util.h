#pragma once
#include <string>
#include <functional>
#define ARDUINOJSON_ENABLE_STD_STRING 1
#define ARDUINOJSON_USE_LONG_LONG 1
#include <ArduinoJson.h>
namespace esphome { namespace json {
using json_build_t = std::function<void(JsonObject)>;
inline std::string build_json(const json_build_t &f) { JsonDocument d; JsonObject o = d.to<JsonObject>(); f(o); std::string s; serializeJson(d, s); return s; }
inline JsonDocument parse_json(const std::string &data) { JsonDocument d; if (deserializeJson(d, data)) { JsonDocument e; return e; } return d; }
}}
