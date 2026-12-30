#pragma once
#include <cstdio>
#define ESP_LOGI(tag, ...) do { if (getenv("VERBOSE")) { printf("  [%s] ", tag); printf(__VA_ARGS__); printf("\n"); } } while (0)
#define ESP_LOGW ESP_LOGI
#define ESP_LOGE ESP_LOGI
#include <cstdlib>
