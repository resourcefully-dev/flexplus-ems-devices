"""What the tests share."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import esp32_ct  # noqa: E402
from demo import BOARD  # noqa: E402

API_KEY = "AQIDBAUGBwgJCgsMDQ4PEBESExQVFhcYGRobHB0eHyA="
NETWORK = {"wifi_ssid": "home", "wifi_password": "password-1", "hotspot_same": True}


def state(device_id="esp32-ct-a1b2c3", **changes):
    return {**esp32_ct.new_state(device_id, dict(BOARD)), **changes}
