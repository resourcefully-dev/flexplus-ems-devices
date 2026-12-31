// What the update command of flexplus_profile.h needs from the ESP32 itself: a restart into the
// firmware the board ran before the last update. The ESP32 keeps two firmwares, and an update
// writes the new one over the older of them, so after an update the other one is the one before.
// packages/remote-update.yaml includes this file and hands the function to the profile.

#pragma once

#include <esp_ota_ops.h>

#include "esphome/core/application.h"

namespace flexplus {

// Restart into the other firmware on the board. False when there is none that can start.
inline bool boot_previous_firmware() {
  const esp_partition_t *other = esp_ota_get_next_update_partition(nullptr);
  if (other == nullptr || esp_ota_set_boot_partition(other) != ESP_OK)
    return false;  // set_boot_partition checks the firmware there first
  esphome::App.safe_reboot();
  return true;
}

}  // namespace flexplus
