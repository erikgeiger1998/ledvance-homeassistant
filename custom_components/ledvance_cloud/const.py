"""Constants for the Ledvance SMART+ Cloud integration."""

from __future__ import annotations

from datetime import timedelta

DOMAIN = "ledvance_cloud"
MANUFACTURER = "LEDVANCE"

CONF_REGION = "region"

REGION_EU = "EU"
REGION_US = "US"
REGIONS = [REGION_EU, REGION_US]
DEFAULT_REGION = REGION_EU

# ---------------------------------------------------------------------------
# ENDPOINT ASSUMPTIONS (single place to change)
# ---------------------------------------------------------------------------
# LEDVANCE SMART+ WiFi is a Tuya OEM platform. There is no public Ledvance API,
# so this integration uses the "HomeAssistant skill" gateway of the Tuya
# platform (the same one used by the legacy Home Assistant Tuya integration and
# the open-source `tuyaha` client). It accepts the app account's email +
# password directly, so no IoT-platform keys / local keys / IPs are needed.
# If Ledvance/Tuya move these hosts, change them here only.
REGION_ENDPOINTS: dict[str, str] = {
    REGION_EU: "https://px1.tuyaeu.com",
    REGION_US: "https://px1.tuyaus.com",
}

# Phone country code sent with the login (the gateway needs one). It only has
# to be a valid code that routes to the right data centre for the region.
REGION_COUNTRY_CODES: dict[str, str] = {
    REGION_EU: "49",
    REGION_US: "1",
}

# Account "bizType" values tried in order at login. Ledvance SMART+ accounts
# live on the Tuya platform; depending on the app generation, one of these
# schema names is accepted. The first that works is remembered.
BIZ_TYPES: tuple[str, ...] = ("smart_life", "tuya")

DEFAULT_SCAN_INTERVAL = timedelta(seconds=30)

# The gateway rate-limits full discovery (device list); between discoveries
# per-device state queries are used instead.
DISCOVERY_INTERVAL_SECONDS = 600

REQUEST_TIMEOUT_SECONDS = 15

# Colour temperature range (Kelvin) exposed to Home Assistant. The cloud uses a
# 1000..10000 scale (1000 = warmest, 10000 = coolest) that is mapped linearly
# onto this range.
MIN_KELVIN = 2700
MAX_KELVIN = 6500
TUYA_CT_MIN = 1000
TUYA_CT_MAX = 10000

# Device categories (Tuya "ha_type") handled by each platform.
CATEGORY_LIGHT = "light"
CATEGORIES_IGNORED = {"scene"}
