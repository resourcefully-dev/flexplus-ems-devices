"""What the tests share."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import esp32_ct  # noqa: E402
from demo import BOARD  # noqa: E402

API_KEY = "AQIDBAUGBwgJCgsMDQ4PEBESExQVFhcYGRobHB0eHyA="
NETWORK = {"wifi_ssid": "home", "wifi_password": "password-1", "hotspot_same": True}


OLD_PACKAGES = Path(__file__).resolve().parent / "old_packages"


def channels(*names, pins=esp32_ct.CLAMP_PINS):
    """What the page sends for clamps on a circuit each, none of them with a key yet."""
    return {"form": "channels", "voltage": 230, "relay": {"on": False},
            "clamps": [{"pin": pin, "name": name} for pin, name in zip(pins, names)]}


def state(device_id="esp32-ct-a1b2c3", **changes):
    return {**esp32_ct.new_state(device_id, dict(BOARD)), **changes}
