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
# PROTOCOL CONSTANTS (single place to change)
# ---------------------------------------------------------------------------
# The LEDVANCE SMART+ iOS/Android app logs in against the Tuya mobile API
# (observed: a1.tuyaeu.com) using LEDVANCE's own OEM app credentials. The
# endpoint, request signing and credentials below follow the open-source
# project https://github.com/buggedcom/hass-ledvance (MIT, see NOTICE).
REGION_ENDPOINTS: dict[str, str] = {
    REGION_EU: "https://a1.tuyaeu.com/api.json",
    REGION_US: "https://a1.tuyaus.com/api.json",
}

# Country code sent with the e-mail login. Any valid code works for routing to
# the regional data centre; it is not shown in the UI.
REGION_COUNTRY_CODES: dict[str, int] = {
    REGION_EU: 49,
    REGION_US: 1,
}

# LEDVANCE SMART+ OEM app credentials (extracted from the public app by the
# hass-ledvance project). Used to sign every request.
TUYA_CLIENT_ID = "fx3fvkvusmw45d7jn8xh"
TUYA_SECRET_KEY = (
    "A_armptsqyfpxa4ftvtc739ardncett3uy_cgqx3ku34mh5qdesd7fcaru3gx7tyurr"
)
TUYA_DEVICE_ID = "5fe5abb36728cce7b9cd2185625edccbd6d9bd787e40"
TUYA_USER_AGENT = "TY-UA=APP/Android/1.1.6/SDK/null"
TUYA_APP_VERSION = "1.1.6"
TUYA_SDK_VERSION = "3.10.0"

DEFAULT_SCAN_INTERVAL = timedelta(seconds=30)

# Full device list/schema is re-read this often; between those, only the
# lightweight per-device DPS state is polled.
DISCOVERY_INTERVAL_SECONDS = 600

REQUEST_TIMEOUT_SECONDS = 15

# Colour temperature range (Kelvin) exposed to Home Assistant. The device's
# own scale (typically 0..1000, 0 = warm) is mapped linearly onto this range.
MIN_KELVIN = 2700
MAX_KELVIN = 6500

# Device categories (derived from the device schema).
CATEGORY_LIGHT = "light"
CATEGORY_SWITCH = "switch"
CATEGORY_UNSUPPORTED = "unsupported"
CATEGORIES_IGNORED = {CATEGORY_UNSUPPORTED}
