"""Constants for the Ledvance SMART+ Cloud integration."""

from __future__ import annotations

from datetime import timedelta

DOMAIN = "ledvance_cloud"
MANUFACTURER = "LEDVANCE"

CONF_REGION = "region"
CONF_SESSIONID = "sessionid"
CONF_APPID = "appid"

REGION_EU = "EU"
REGION_US = "US"
REGIONS = [REGION_EU, REGION_US]
DEFAULT_REGION = REGION_EU

# ---------------------------------------------------------------------------
# PROTOCOL CONSTANTS (single place to change)
# ---------------------------------------------------------------------------
# The LEDVANCE SMART+ app talks to LEDVANCE's own cloud (observed via a proxy
# capture of the iOS app). Requests carry a `sessionid` JWT header plus an
# `appid` header; there is no signing.
# NOTE: the US host is an assumption (mirrors the EU naming); change it here.
REGION_BASE_URLS: dict[str, str] = {
    REGION_EU: "https://eucloud.ledvanceiot.com",
    REGION_US: "https://uscloud.ledvanceiot.com",
}

DEFAULT_APPID = "ed7ed022c36943d59f14a2f4fef587e6"
DEFAULT_USER_AGENT = (
    "smartunify/2.1.47 (com.ledvance.smartunify; build:26092901; iOS 27.3.0) "
    "Alamofire/5.12.0"
)

PATH_FAMILY_LIST = "/v3/family/list"
PATH_FAMILY_DETAIL = "/v3/family/{family_id}/detail"
PATH_FAMILY_DEVICES = "/v3/devices/resources/family"
PATH_GROUPS = "/api/groups"

DEFAULT_SCAN_INTERVAL = timedelta(seconds=30)

# The family list is re-read this often; devices are read on every poll.
DISCOVERY_INTERVAL_SECONDS = 600

REQUEST_TIMEOUT_SECONDS = 15

# Colour temperature range (Kelvin) exposed to Home Assistant. The device's
# own scale (typically 0..1000, 0 = warm) is mapped linearly onto this range.
MIN_KELVIN = 2700
MAX_KELVIN = 6500

# Device categories (derived from the device data).
CATEGORY_LIGHT = "light"
CATEGORY_SWITCH = "switch"
CATEGORY_UNSUPPORTED = "unsupported"
CATEGORIES_IGNORED = {CATEGORY_UNSUPPORTED}
