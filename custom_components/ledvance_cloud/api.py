"""Async cloud client for LEDVANCE SMART+ (LEDVANCE's own cloud).

Protocol (observed from the iOS app via a proxy capture):

* Base URL  https://eucloud.ledvanceiot.com
* Headers   ``sessionid`` (JWT), ``appid``, ``content-type: application/json``
            and the app's ``User-Agent``. No request signing.
* GET /v3/family/list                                   -> families
* GET /v3/family/{id}/detail                            -> family detail
* GET /v3/devices/resources/family?familyId={id}        -> devices + state

The exact JSON layout of the device responses has not been captured yet, so
parsing below is deliberately tolerant. Controlling devices is NOT implemented:
the control request has not been captured (see ``async_send_command``).

Everything endpoint/protocol specific lives in the "PROTOCOL LAYER" section.
"""

from __future__ import annotations

import asyncio
import colorsys
from dataclasses import dataclass, field
import json
import logging
import re
import time
from typing import Any

import aiohttp

from .const import (
    CATEGORY_LIGHT,
    CATEGORY_SWITCH,
    CATEGORY_UNSUPPORTED,
    DEFAULT_USER_AGENT,
    DISCOVERY_INTERVAL_SECONDS,
    MAX_KELVIN,
    MIN_KELVIN,
    PATH_FAMILY_DETAIL,
    PATH_FAMILY_DEVICES,
    PATH_FAMILY_LIST,
    PATH_GROUPS,
    REGION_BASE_URLS,
    REQUEST_TIMEOUT_SECONDS,
)

_LOGGER = logging.getLogger(__name__)

# DPS codes
_SWITCH_CODES = ("switch_led", "switch_1", "switch")
_BRIGHT_CODES = ("bright_value", "bright_value_v2")
_TEMP_CODES = ("temp_value", "temp_value_v2")
_COLOUR_CODES = ("colour_data", "colour_data_v2")
_MODE_CODE = "work_mode"


class LedvanceError(Exception):
    """Base error."""


class LedvanceAuthError(LedvanceError):
    """Session invalid / expired (HTTP 401/403 or auth error body)."""


class LedvanceConnectionError(LedvanceError):
    """Network / timeout / unreachable server."""


class LedvanceApiError(LedvanceError):
    """The server answered with an error."""


def redact(value: str | None) -> str:
    """Show only the first/last 4 characters of a secret."""
    if not value:
        return "<empty>"
    if len(value) <= 8:
        return "****"
    return f"{value[:4]}…{value[-4:]}"


# ---------------------------------------------------------------------------
# Device model
# ---------------------------------------------------------------------------
def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("true", "1", "on", "yes")


def _prop(item: dict[str, Any]) -> dict[str, Any]:
    prop = item.get("property")
    if isinstance(prop, str):
        try:
            prop = json.loads(prop)
        except ValueError:
            prop = {}
    return prop if isinstance(prop, dict) else {}


@dataclass
class LedvanceDevice:
    """A cloud device: schema (code -> DPS id) and current DPS values."""

    device_id: str
    gateway_id: str
    name: str
    category: str
    online: bool
    schema: list[dict[str, Any]] = field(default_factory=list)
    dps: dict[str, Any] = field(default_factory=dict)  # DPS id (str) -> value
    # resource metadata: resource_id, device_serial, resource_type,
    # global_status, channel_no, is_camera
    meta: dict[str, Any] = field(default_factory=dict)

    # --- schema helpers ---
    def _id(self, *codes: str) -> tuple[str | None, str | None]:
        """Return (code, dps_id) of the first code present in the schema."""
        for code in codes:
            for item in self.schema:
                if item.get("code") == code and item.get("id") is not None:
                    return code, str(item["id"])
        # Schema-less devices: the cloud reports values keyed by code.
        for code in codes:
            if code in self.dps:
                return code, code
        return None, None

    def _range(self, code: str | None, default: tuple[int, int]) -> tuple[int, int]:
        for item in self.schema:
            if item.get("code") == code:
                prop = _prop(item)
                if "min" in prop and "max" in prop:
                    return int(prop["min"]), int(prop["max"])
        return default

    @property
    def _switch_id(self) -> str | None:
        return self._id(*_SWITCH_CODES)[1]

    @property
    def _bright(self) -> tuple[str | None, tuple[int, int]]:
        code, dp = self._id(*_BRIGHT_CODES)
        return dp, self._range(code, (10, 1000))

    @property
    def _temp(self) -> tuple[str | None, tuple[int, int]]:
        code, dp = self._id(*_TEMP_CODES)
        return dp, self._range(code, (0, 1000))

    @property
    def _colour(self) -> tuple[str | None, str | None]:
        return self._id(*_COLOUR_CODES)

    @property
    def _mode_id(self) -> str | None:
        return self._id(_MODE_CODE)[1]

    # --- capabilities ---
    @property
    def supports_color(self) -> bool:
        return self._colour[1] is not None

    @property
    def supports_color_temp(self) -> bool:
        return self._temp[0] is not None

    @property
    def supports_brightness(self) -> bool:
        return self._bright[0] is not None or self.supports_color

    # --- state ---
    @property
    def is_on(self) -> bool | None:
        """On/off state, or None when the cloud reports no switch value."""
        sw = self._switch_id
        if sw is None or sw not in self.dps:
            return None
        return _truthy(self.dps[sw])

    @property
    def in_color_mode(self) -> bool:
        mode = self._mode_id
        return (
            self.supports_color
            and mode is not None
            and self.dps.get(mode) == "colour"
        )

    def _hsv(self) -> tuple[float, float, float] | None:
        """Current colour as (hue 0-360, sat 0-1, val 0-1)."""
        _, dp = self._colour
        raw = self.dps.get(dp) if dp else None
        if not raw:
            return None
        try:
            if isinstance(raw, dict) or str(raw).lstrip().startswith("{"):
                obj = raw if isinstance(raw, dict) else json.loads(str(raw))
                return (
                    float(obj["h"]) % 360,
                    float(obj["s"]) / 1000,
                    float(obj["v"]) / 1000,
                )
            text = str(raw).strip()
            if len(text) == 12:  # HHHHSSSSVVVV, s/v 0-1000
                return (
                    int(text[0:4], 16) % 360,
                    int(text[4:8], 16) / 1000,
                    int(text[8:12], 16) / 1000,
                )
            if len(text) == 14:  # RRGGBBHHHHSSVV, s/v 0-255
                return (
                    int(text[6:10], 16) % 360,
                    int(text[10:12], 16) / 255,
                    int(text[12:14], 16) / 255,
                )
        except (ValueError, KeyError, TypeError):
            return None
        return None

    @property
    def brightness(self) -> int | None:
        """Brightness 1..255."""
        if self.in_color_mode and (hsv := self._hsv()):
            return max(1, min(255, round(hsv[2] * 255)))
        dp, (lo, hi) = self._bright
        raw = self.dps.get(dp) if dp else None
        if raw is None:
            return None
        ratio = (max(lo, min(hi, int(raw))) - lo) / max(hi - lo, 1)
        return round(ratio * 254 + 1)

    @property
    def color_temp_kelvin(self) -> int | None:
        dp, (lo, hi) = self._temp
        raw = self.dps.get(dp) if dp else None
        if raw is None:
            return None
        ratio = (max(lo, min(hi, int(raw))) - lo) / max(hi - lo, 1)
        return round(MIN_KELVIN + ratio * (MAX_KELVIN - MIN_KELVIN))

    @property
    def rgb_color(self) -> tuple[int, int, int] | None:
        hsv = self._hsv()
        if hsv is None:
            return None
        r, g, b = colorsys.hsv_to_rgb(hsv[0] / 360, hsv[1], 1.0)
        return round(r * 255), round(g * 255), round(b * 255)

    # --- commands ---
    def build_dps(self, commands: dict[str, Any]) -> dict[str, Any]:
        """Translate high-level commands into a DPS publish dict."""
        out: dict[str, Any] = {}
        sw = self._switch_id
        if "power" in commands and sw:
            out[sw] = bool(commands["power"])
        mode = self._mode_id
        bright_dp, (b_lo, b_hi) = self._bright
        temp_dp, (t_lo, t_hi) = self._temp
        colour_code, colour_dp = self._colour

        if "rgb_color" in commands and colour_dp:
            r, g, b = commands["rgb_color"]
            h, s, _ = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
            bright = int(commands.get("brightness", self.brightness or 255))
            v = max(10, round(bright / 255 * 1000))
            out[colour_dp] = self._encode_colour(
                colour_code, round(h * 360) % 360, round(s * 1000), v
            )
            if mode:
                out[mode] = "colour"
        elif "color_temp_kelvin" in commands and temp_dp:
            kelvin = max(MIN_KELVIN, min(MAX_KELVIN, int(commands["color_temp_kelvin"])))
            ratio = (kelvin - MIN_KELVIN) / (MAX_KELVIN - MIN_KELVIN)
            out[temp_dp] = round(t_lo + ratio * (t_hi - t_lo))
            if mode:
                out[mode] = "white"
            if "brightness" in commands and bright_dp:
                out[bright_dp] = self._ha_to_bright(commands["brightness"], b_lo, b_hi)
        elif "brightness" in commands:
            if self.in_color_mode and colour_dp and (hsv := self._hsv()):
                v = max(10, round(int(commands["brightness"]) / 255 * 1000))
                out[colour_dp] = self._encode_colour(
                    colour_code, round(hsv[0]), round(hsv[1] * 1000), v
                )
            elif bright_dp:
                out[bright_dp] = self._ha_to_bright(commands["brightness"], b_lo, b_hi)
        return out

    @staticmethod
    def _ha_to_bright(value: int, lo: int, hi: int) -> int:
        value = max(1, min(255, int(value)))
        return round((value - 1) / 254 * (hi - lo) + lo)

    @staticmethod
    def _encode_colour(code: str | None, h: int, s: int, v: int) -> str:
        if code == "colour_data_v2":
            return json.dumps({"h": h, "s": s, "v": v}, separators=(",", ":"))
        return f"{h:04X}{s:04X}{v:04X}"

    def apply_commands(self, commands: dict[str, Any]) -> None:
        """Optimistically merge commands into the local state."""
        self.dps.update(self.build_dps(commands))



# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------
_ID_KEYS = (
    "deviceId", "device_id", "resourceId", "deviceSerial", "id",
    "devId", "uuid", "iotId", "did",
)
_NAME_KEYS = ("name", "deviceName", "device_name")
_ONLINE_KEYS = ("online", "isOnline", "is_online", "onlineStatus")
_STATUS_KEYS = ("status", "dps", "state", "properties", "statusMap", "dpStatus")
_FAMILY_ID_KEYS = ("familyId", "family_id", "id")
_LIST_KEYS = (
    "devices", "deviceList", "list", "records", "items", "rows", "resources",
    "families", "familyList", "result", "data",
)


def _shape(data: Any, depth: int = 2) -> Any:
    """Describe a JSON value without leaking any values (keys/types/lengths)."""
    if isinstance(data, dict):
        return {
            str(k): _shape(v, depth - 1) if depth > 0 else type(v).__name__
            for k, v in data.items()
        }
    if isinstance(data, list):
        shape: dict[str, Any] = {"list_len": len(data)}
        if data and isinstance(data[0], dict):
            shape["item_keys"] = {
                str(k): type(v).__name__ for k, v in data[0].items()
            }
        return shape
    return type(data).__name__


def _first(item: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        if item.get(key) is not None:
            return item[key]
    return None


def _extract_list(data: Any) -> list[dict[str, Any]]:
    """Find the list of objects in an unknown response layout."""
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if isinstance(data, dict):
        for key in _LIST_KEYS:
            if isinstance(data.get(key), list):
                return [x for x in data[key] if isinstance(x, dict)]
        for value in data.values():
            if isinstance(value, list) and value and isinstance(value[0], dict):
                return value
            if isinstance(value, dict):
                found = _extract_list(value)
                if found:
                    return found
    return []


_JOIN_KEYS = ("deviceSerial", "deviceId", "resourceId")
_LIGHT_TOKENS = frozenset(
    {"light", "lights", "lighting", "lamp", "bulb", "led", "dimmer", "strip"}
)
_SWITCH_TOKENS = frozenset({"switch", "plug", "socket", "outlet", "relay", "power"})
_SENSOR_TOKENS = frozenset(
    {"sensor", "detector", "contact", "motion", "pir", "smoke", "leak", "remote"}
)


def _dict_list(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return [x for x in value if isinstance(x, dict)]
    return []


def _join_resources(data: Any) -> list[dict[str, Any]] | None:
    """Join ``resources`` and ``deviceInfos`` by deviceSerial (or id fallbacks).

    Returns None when the response does not have that layout. Items that only
    exist on one side are kept, so nothing is silently dropped.
    """
    if not isinstance(data, dict) or not (
        isinstance(data.get("resources"), list)
        or isinstance(data.get("deviceInfos"), list)
    ):
        return None
    resources = _dict_list(data.get("resources"))
    infos = _dict_list(data.get("deviceInfos"))

    by_key: dict[str, dict[str, Any]] = {}
    for info in infos:
        for key_name in _JOIN_KEYS:
            if info.get(key_name) is not None:
                by_key.setdefault(str(info[key_name]), info)

    used: set[int] = set()
    merged: list[dict[str, Any]] = []
    for res in resources:
        info = next(
            (
                by_key[str(res[k])]
                for k in _JOIN_KEYS
                if res.get(k) is not None and str(res[k]) in by_key
            ),
            None,
        )
        item = dict(res)
        if info is not None:
            used.add(id(info))
            for key, value in info.items():
                if key == "status":
                    item["deviceStatus"] = value  # keep apart from DPS status
                elif item.get(key) is None:
                    item[key] = value
        merged.append(item)
    for info in infos:
        if id(info) not in used:
            item = dict(info)
            if "status" in item:
                item["deviceStatus"] = item.pop("status")
            merged.append(item)
    return merged


def _tokens(*values: Any) -> set[str]:
    return {
        t for v in values if v is not None
        # split CamelCase ("LightSource" -> "light source") before lower-casing
        for t in re.split(
            r"[^a-z0-9]+", re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(v)).lower()
        )
        if t
    }


class LedvanceCloudClient:
    """Cloud client authenticated by a ``sessionid`` JWT."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        sessionid: str,
        appid: str,
        region: str,
    ) -> None:
        self._session = session
        self._sessionid = sessionid
        self._appid = appid
        self._base = REGION_BASE_URLS[region]
        self._family_ids: list[str] = []
        self._last_discovery: float = 0.0
        self._diag_seen: set[tuple[str, str]] = set()
        self._diag_families: set[str] = set()
        self._warned_devices: set[str] = set()
        self._last_counts: tuple[int, int] | None = None
        self._sample_logged = False
        self._kinds_logged = False

    # =====================================================================
    # PROTOCOL LAYER - swap here if endpoints / headers change
    # =====================================================================
    def _headers(self) -> dict[str, str]:
        return {
            "sessionid": self._sessionid,
            "appid": self._appid,
            "content-type": "application/json",
            "accept": "application/json",
            "User-Agent": DEFAULT_USER_AGENT,
        }

    @staticmethod
    def _unwrap(body: Any) -> Any:
        """Strip an optional {code, msg, data} envelope; detect auth errors."""
        if (
            isinstance(body, dict)
            and "code" not in body
            and isinstance(body.get("meta"), dict)
            and "code" in body["meta"]
        ):
            # {"meta": {"code", "message"}, "<payload key>": ...} envelope
            meta = body["meta"]
            code = meta.get("code")
            msg = str(meta.get("message") or "")
            if str(code).lower() in ("0", "200", "success", "ok"):
                return body
            probe = f"{code} {msg}".lower()
            if str(code) in ("401", "403") or any(
                w in probe for w in ("unauthor", "session", "token", "expired", "forbidden")
            ):
                raise LedvanceAuthError(f"{code}: {msg}")
            # Unknown success code: do not fail, let the payload be parsed.
            return body
        if not isinstance(body, dict) or "code" not in body:
            return body
        code = body.get("code")
        msg = str(body.get("msg") or body.get("message") or "")
        if str(code).lower() in ("0", "200", "success", "ok"):
            for key in ("data", "result"):
                if key in body:
                    return body[key]
            return body
        probe = f"{code} {msg}".lower()
        if str(code) in ("401", "403") or any(
            w in probe for w in ("unauthor", "session", "token", "expired", "forbidden")
        ):
            raise LedvanceAuthError(f"{code}: {msg}")
        raise LedvanceApiError(f"{code}: {msg}")

    async def _get(self, path: str, params: dict[str, str] | None = None) -> Any:
        url = f"{self._base}{path}"
        _LOGGER.debug(
            "GET %s params=%s sessionid=%s appid=%s",
            url, params, redact(self._sessionid), redact(self._appid),
        )
        try:
            async with asyncio.timeout(REQUEST_TIMEOUT_SECONDS):
                async with self._session.get(
                    url, params=params, headers=self._headers()
                ) as resp:
                    status = resp.status
                    if status in (401, 403):
                        raise LedvanceAuthError(f"HTTP {status}")
                    if status >= 500:
                        raise LedvanceConnectionError(f"Server error {status}")
                    if status >= 400:
                        self._diag(path, params, status, None)
                        raise LedvanceApiError(f"HTTP {status}")
                    body = await resp.json(content_type=None)
        except TimeoutError as err:
            raise LedvanceConnectionError("Timeout talking to Ledvance cloud") from err
        except aiohttp.ClientError as err:
            raise LedvanceConnectionError(str(err)) from err
        except ValueError as err:
            raise LedvanceApiError("Invalid JSON from server") from err
        self._diag(path, params, status, body)
        return self._unwrap(body)

    def _diag(
        self,
        path: str,
        params: dict[str, str] | None,
        status: int,
        body: Any,
    ) -> None:
        """Log (once per endpoint) status and response shape - never values."""
        key = (path, json.dumps(params, sort_keys=True) if params else "")
        if key in self._diag_seen:
            return
        self._diag_seen.add(key)
        _LOGGER.warning(
            "Ledvance diagnostic: GET %s params=%s -> HTTP %s, response shape=%s",
            path,
            sorted(params) if params else None,
            status,
            _shape(body) if body is not None else "<no body>",
        )

    # =====================================================================
    # Families / devices
    # =====================================================================
    async def async_get_families(self) -> list[str]:
        """Return the family ids of the account (GET /v3/family/list)."""
        data = await self._get(PATH_FAMILY_LIST)
        ids = [
            str(fid)
            for item in _extract_list(data)
            if (fid := _first(item, _FAMILY_ID_KEYS)) is not None
        ]
        _LOGGER.debug("Families: %s", [redact(i) for i in ids])
        return ids

    async def async_validate(self) -> list[str]:
        """Validate the session; raises LedvanceAuthError if rejected."""
        return await self.async_get_families()

    async def async_get_family_detail(self, family_id: str) -> Any:
        """GET /v3/family/{id}/detail (not needed for discovery)."""
        return await self._get(PATH_FAMILY_DETAIL.format(family_id=family_id))

    @staticmethod
    def _category(item: dict[str, Any], status: dict[str, Any]) -> str:
        # Cameras are not controllable lights/plugs.
        if item.get("isCamera") in (1, True, "1", "true"):
            return CATEGORY_UNSUPPORTED
        codes = set(status)
        if codes & set(_BRIGHT_CODES + _TEMP_CODES + _COLOUR_CODES) or "switch_led" in codes:
            return CATEGORY_LIGHT
        if any(str(c).startswith("switch") for c in codes):
            return CATEGORY_SWITCH
        raw = [
            item.get(k)
            for k in (
                "deviceCategory", "resourceCategory", "deviceType", "catId",
                "category", "productType", "type",
            )
        ]
        tokens = _tokens(*raw)
        text = " ".join(str(v).lower() for v in raw if v is not None)
        # Sensors (e.g. ContactSensor, MotionDetector) report no on/off state and
        # are not switches: no entity until a sensor platform is added.
        if tokens & _SENSOR_TOKENS:
            return CATEGORY_UNSUPPORTED
        if tokens & _LIGHT_TOKENS or any(w in text for w in ("light", "lamp", "bulb")):
            return CATEGORY_LIGHT
        if tokens & _SWITCH_TOKENS or any(w in text for w in ("plug", "socket", "outlet")):
            return CATEGORY_SWITCH
        # Unknown kind: never leave a device without an entity.
        return CATEGORY_SWITCH

    def _parse_device(self, item: dict[str, Any]) -> LedvanceDevice | None:
        dev_id = _first(item, _ID_KEYS)
        if dev_id is None:
            _LOGGER.warning(
                "Ledvance: skipping item without a device id; keys=%s",
                {str(k): type(v).__name__ for k, v in item.items()},
            )
            return None
        raw_status = _first(item, _STATUS_KEYS)
        status: dict[str, Any] = {}
        if isinstance(raw_status, dict):
            status = {str(k): v for k, v in raw_status.items()}
        elif isinstance(raw_status, list):
            status = {
                str(s["code"]): s.get("value")
                for s in raw_status
                if isinstance(s, dict) and "code" in s
            }
        online = _first(item, _ONLINE_KEYS)
        # Resource items: unique per channel of a physical device.
        channel = item.get("channelNo")
        try:
            channel_no = int(channel) if channel is not None else 0
        except (TypeError, ValueError):
            channel_no = 0
        unique_id = f"{dev_id}_{channel_no}" if channel_no > 0 else str(dev_id)
        meta = {
            "resource_id": item.get("resourceId"),
            "device_serial": item.get("deviceSerial"),
            "resource_type": item.get("resourceType"),
            "global_status": item.get("globalStatus"),
            "channel_no": channel_no,
            "is_camera": item.get("isCamera"),
            "device_type": item.get("deviceType"),
            "device_category": item.get("deviceCategory"),
            "resource_category": item.get("resourceCategory"),
            "cat_id": item.get("catId"),
            "feature": item.get("feature"),
            "version": item.get("version"),
            "ext_infos": item.get("extInfos"),
            "offline_time": item.get("offlineTime"),
            "device_status": item.get("deviceStatus"),
        }
        return LedvanceDevice(
            device_id=unique_id,
            gateway_id=str(dev_id),
            name=str(_first(item, _NAME_KEYS) or dev_id),
            category=self._category(item, status),
            # globalStatus semantics are unknown, so it is only preserved in
            # meta; explicit online flags are honoured when present.
            online=True if online is None else _truthy(online),
            schema=[],
            dps=status,
            meta=meta,
        )

    async def async_get_devices(self) -> dict[str, LedvanceDevice]:
        """Return all devices of all families keyed by device_id."""
        now = time.time()
        if not self._family_ids or now - self._last_discovery >= DISCOVERY_INTERVAL_SECONDS:
            self._family_ids = await self.async_get_families()
            self._last_discovery = now

        devices: dict[str, LedvanceDevice] = {}
        raw_items: list[dict[str, Any]] = []
        last_data: Any = None
        for family_id in self._family_ids:
            await self._async_diagnose_family(family_id)
            data = await self._get(PATH_FAMILY_DEVICES, {"familyId": family_id})
            last_data = data
            joined = _join_resources(data)
            for item in joined if joined is not None else _extract_list(data):
                raw_items.append(item)
                device = self._parse_device(item)
                if device is None:
                    continue
                if device.category == CATEGORY_UNSUPPORTED:
                    masked = redact(device.device_id)
                    if masked not in self._warned_devices:
                        self._warned_devices.add(masked)
                        _LOGGER.warning(
                            "Ledvance: device %s has no recognised type/category and "
                            "will have no entity; keys=%s",
                            masked,
                            {str(k): type(v).__name__ for k, v in item.items()},
                        )
                devices[device.device_id] = device

        if devices and not self._kinds_logged:
            self._kinds_logged = True
            kinds = sorted(
                {
                    (
                        str(d.meta.get("device_category")),
                        str(d.meta.get("resource_category")),
                        str(d.meta.get("device_type")),
                        str(d.meta.get("cat_id")),
                    )
                    for d in devices.values()
                }
            )
            _LOGGER.warning(
                "Ledvance: distinct (deviceCategory, resourceCategory, deviceType, "
                "catId) seen across %d device(s): %s",
                len(devices),
                kinds,
            )

        entities = sum(d.category != CATEGORY_UNSUPPORTED for d in devices.values())
        if (not devices or not entities) and not self._sample_logged:
            self._sample_logged = True
            histogram: dict[str, int] = {}
            for it in raw_items:
                key = (
                    f"resourceType={it.get('resourceType')} "
                    f"isCamera={it.get('isCamera')} channelNo>0="
                    f"{bool((it.get('channelNo') or 0) > 0) if isinstance(it.get('channelNo'), (int, float)) else None}"
                )
                histogram[key] = histogram.get(key, 0) + 1
            _LOGGER.warning(
                "Ledvance: no entities could be created. %s response shape=%s; "
                "sample item keys/types=%s; item kinds=%s",
                PATH_FAMILY_DEVICES,
                _shape(last_data),
                {str(k): type(v).__name__ for k, v in raw_items[0].items()}
                if raw_items
                else None,
                histogram,
            )

        counts = (len(self._family_ids), len(devices))
        if counts != self._last_counts:
            self._last_counts = counts
            _LOGGER.warning(
                "Ledvance: parsed %d family(ies) and %d device(s) (%d with entities)",
                counts[0],
                counts[1],
                entities,
            )
        return devices

    async def _async_diagnose_family(self, family_id: str) -> None:
        """Once per family, probe the detail and groups endpoints (shapes only)."""
        if family_id in self._diag_families:
            return
        self._diag_families.add(family_id)
        for path in (
            PATH_FAMILY_DETAIL.format(family_id=family_id),
            PATH_GROUPS,
        ):
            params = {"familyId": family_id} if path == PATH_GROUPS else None
            try:
                await self._get(path, params)
            except LedvanceError as err:
                _LOGGER.warning("Ledvance diagnostic: GET %s failed: %s", path, err)

    # =====================================================================
    # Commands
    # =====================================================================
    async def async_send_command(
        self, device_id: str, commands: dict[str, Any]
    ) -> None:
        """Control a device - NOT IMPLEMENTED YET.

        The request the app sends to switch/dim a device has not been
        captured, so the endpoint and body are unknown. Add it here once known.
        """
        raise LedvanceApiError(
            "Controlling devices is not supported yet (control endpoint unknown)"
        )
