"""Async cloud client for LEDVANCE SMART+ (Tuya OEM platform).

PROTOCOL ASSUMPTIONS (no live capture was available; based on the open-source
`tuyaha` client and the legacy Home Assistant Tuya integration):

* Login:    POST  {base}/homeassistant/auth.do   (form: userName, password,
            countryCode, bizType, from="tuya")
            -> {"access_token", "refresh_token", "expires_in", ...}
            or {"responseStatus": "error", "errorMsg": "..."}
* Refresh:  GET   {base}/homeassistant/access.do?grant_type=refresh_token
            &refresh_token=...
* Skill:    POST  {base}/homeassistant/skill  (JSON)
            {"header": {"name", "namespace", "payloadVersion": 1},
             "payload": {"accessToken", ...}}
            - discovery/Discovery            -> payload.devices[]
            - query/QueryDevice (devId)      -> payload.data
            - control/<action> (devId,value) -> header.code == "SUCCESS"
  Actions: turnOnOff (1/0), brightnessSet (10-100 %), colorTemperatureSet
  (1000-10000), colorSet ({"hue","saturation","brightness"}).

Everything endpoint/protocol specific lives in the "PROTOCOL LAYER" section so
it can be swapped in one place (e.g. for a signed mobile API).
"""

from __future__ import annotations

import asyncio
import colorsys
from dataclasses import dataclass, field
import logging
import time
from typing import Any

import aiohttp

from .const import (
    BIZ_TYPES,
    DISCOVERY_INTERVAL_SECONDS,
    MAX_KELVIN,
    MIN_KELVIN,
    REGION_COUNTRY_CODES,
    REGION_ENDPOINTS,
    REQUEST_TIMEOUT_SECONDS,
    TUYA_CT_MAX,
    TUYA_CT_MIN,
)

_LOGGER = logging.getLogger(__name__)

# Refresh the token this many seconds before it really expires.
_EXPIRY_MARGIN = 60


class LedvanceError(Exception):
    """Base error."""


class LedvanceAuthError(LedvanceError):
    """Invalid credentials or refresh token no longer valid."""


class LedvanceConnectionError(LedvanceError):
    """Network / timeout / unreachable server."""


class LedvanceApiError(LedvanceError):
    """The server answered with an error."""


class _TokenExpired(LedvanceError):
    """Internal: access token rejected, refresh and retry."""


# ---------------------------------------------------------------------------
# Value helpers
# ---------------------------------------------------------------------------
def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("true", "1", "on", "yes")


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def kelvin_to_tuya(kelvin: int) -> int:
    """Map Kelvin (MIN_KELVIN..MAX_KELVIN) to the cloud's 1000..10000 scale."""
    kelvin = max(MIN_KELVIN, min(MAX_KELVIN, int(kelvin)))
    ratio = (kelvin - MIN_KELVIN) / (MAX_KELVIN - MIN_KELVIN)
    return round(TUYA_CT_MIN + ratio * (TUYA_CT_MAX - TUYA_CT_MIN))


def tuya_to_kelvin(value: float) -> int:
    """Map the cloud's 1000..10000 scale to Kelvin."""
    value = max(TUYA_CT_MIN, min(TUYA_CT_MAX, value))
    ratio = (value - TUYA_CT_MIN) / (TUYA_CT_MAX - TUYA_CT_MIN)
    return round(MIN_KELVIN + ratio * (MAX_KELVIN - MIN_KELVIN))


# ---------------------------------------------------------------------------
# Device model
# ---------------------------------------------------------------------------
@dataclass
class LedvanceDevice:
    """A cloud device and its latest reported state (raw DPS-like map)."""

    device_id: str
    name: str
    category: str
    online: bool
    status: dict[str, Any] = field(default_factory=dict)

    # --- capabilities (derived from the keys the cloud reports) ---
    @property
    def supports_brightness(self) -> bool:
        return "brightness" in self.status or self.supports_color

    @property
    def supports_color_temp(self) -> bool:
        return "color_temp" in self.status

    @property
    def supports_color(self) -> bool:
        return isinstance(self.status.get("color"), dict)

    # --- state ---
    @property
    def is_on(self) -> bool:
        return _truthy(self.status.get("state", False))

    @property
    def in_color_mode(self) -> bool:
        return self.supports_color and self.status.get("color_mode") == "colour"

    @property
    def brightness(self) -> int | None:
        """Brightness 0..255 (assumed reported on a 0..255 scale)."""
        if self.in_color_mode:
            value = self.status["color"].get("brightness")
            if value is not None:
                v = _to_float(value)
                # Colour brightness is commonly 0..100; normalise defensively.
                return max(0, min(255, round(v * 255 / 100 if v <= 100 else v)))
        raw = self.status.get("brightness")
        if raw is None:
            return None
        return max(0, min(255, round(_to_float(raw))))

    @property
    def color_temp_kelvin(self) -> int | None:
        raw = self.status.get("color_temp")
        if raw is None:
            return None
        return tuya_to_kelvin(_to_float(raw))

    @property
    def rgb_color(self) -> tuple[int, int, int] | None:
        color = self.status.get("color")
        if not isinstance(color, dict):
            return None
        hue = _to_float(color.get("hue"))
        sat = _to_float(color.get("saturation"))
        if sat > 100:  # some firmwares report 0..255
            sat = sat * 100 / 255
        r, g, b = colorsys.hsv_to_rgb((hue % 360) / 360, min(sat, 100) / 100, 1.0)
        return round(r * 255), round(g * 255), round(b * 255)

    def apply_commands(self, commands: dict[str, Any]) -> None:
        """Optimistically merge commands into the local state."""
        if "power" in commands:
            self.status["state"] = bool(commands["power"])
        if "brightness" in commands:
            self.status["brightness"] = int(commands["brightness"])
        if "color_temp_kelvin" in commands:
            self.status["color_temp"] = kelvin_to_tuya(commands["color_temp_kelvin"])
            self.status["color_mode"] = "white"
        if "rgb_color" in commands:
            hue, sat, _ = _rgb_to_hsv_cloud(commands["rgb_color"])
            bright = commands.get("brightness", self.brightness or 255)
            self.status["color"] = {
                "hue": hue,
                "saturation": sat,
                "brightness": round(int(bright) * 100 / 255),
            }
            self.status["color_mode"] = "colour"


def _rgb_to_hsv_cloud(rgb: tuple[int, int, int]) -> tuple[int, int, int]:
    """RGB (0-255) -> (hue 0-360, saturation 0-100, value 0-100)."""
    h, s, v = colorsys.rgb_to_hsv(rgb[0] / 255, rgb[1] / 255, rgb[2] / 255)
    return round(h * 360) % 360, round(s * 100), round(v * 100)


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------
class LedvanceCloudClient:
    """Cloud client with automatic token refresh."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        email: str,
        password: str,
        region: str,
    ) -> None:
        self._session = session
        self._email = email
        self._password = password
        self._base = REGION_ENDPOINTS[region]
        self._country_code = REGION_COUNTRY_CODES[region]
        self._biz_type: str | None = None

        self.access_token: str | None = None
        self.refresh_token: str | None = None
        self.uid: str | None = None
        self.expires_at: float = 0.0

        self._lock = asyncio.Lock()
        self._devices: dict[str, LedvanceDevice] = {}
        self._last_discovery: float = 0.0

    # =====================================================================
    # PROTOCOL LAYER - swap here if endpoints / signing change
    # =====================================================================
    def _auth_url(self) -> str:
        return f"{self._base}/homeassistant/auth.do"

    def _refresh_url(self) -> str:
        return f"{self._base}/homeassistant/access.do"

    def _skill_url(self) -> str:
        return f"{self._base}/homeassistant/skill"

    def _sign(self, request: dict[str, Any]) -> dict[str, Any]:
        """Request signing hook. The skill gateway needs none (token only)."""
        return request

    async def _http(self, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        """Perform an HTTP call and return decoded JSON."""
        try:
            async with asyncio.timeout(REQUEST_TIMEOUT_SECONDS):
                async with self._session.request(method, url, **kwargs) as resp:
                    if resp.status >= 500:
                        raise LedvanceConnectionError(f"Server error {resp.status}")
                    return await resp.json(content_type=None)
        except TimeoutError as err:
            raise LedvanceConnectionError("Timeout talking to Ledvance cloud") from err
        except aiohttp.ClientError as err:
            raise LedvanceConnectionError(str(err)) from err
        except ValueError as err:
            raise LedvanceApiError("Invalid JSON from server") from err

    def _store_tokens(self, data: dict[str, Any]) -> None:
        self.access_token = data["access_token"]
        self.refresh_token = data.get("refresh_token", self.refresh_token)
        self.uid = data.get("uid", self.uid)
        self.expires_at = time.time() + int(data.get("expires_in", 3600))

    async def _skill_call(
        self, namespace: str, name: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """Call the skill endpoint with the current access token."""
        body = self._sign(
            {
                "header": {"name": name, "namespace": namespace, "payloadVersion": 1},
                "payload": {"accessToken": self.access_token, **payload},
            }
        )
        data = await self._http("POST", self._skill_url(), json=body)
        header = data.get("header", {})
        code = str(header.get("code", ""))
        if code == "SUCCESS":
            return data.get("payload", {})
        msg = str(header.get("msg", ""))
        probe = f"{code} {msg}".lower()
        if "token" in probe or "expired" in probe or "auth" in probe:
            raise _TokenExpired(f"{code}: {msg}")
        raise LedvanceApiError(f"{code}: {msg}")

    # =====================================================================
    # Authentication
    # =====================================================================
    async def async_login(self) -> None:
        """Log in with email/password and store the tokens."""
        biz_types = (self._biz_type,) if self._biz_type else BIZ_TYPES
        last_error = "Login rejected"
        for biz in biz_types:
            data = await self._http(
                "POST",
                self._auth_url(),
                data={
                    "userName": self._email,
                    "password": self._password,
                    "countryCode": self._country_code,
                    "bizType": biz,
                    "from": "tuya",
                },
            )
            if data.get("access_token"):
                self._biz_type = biz
                self._store_tokens(data)
                _LOGGER.debug("Logged in (bizType=%s), token valid %ss",
                              biz, data.get("expires_in"))
                return
            _LOGGER.debug(
                "Auth response (bizType=%s, countryCode=%s): %s",
                biz, self._country_code,
                {k: v for k, v in data.items() if "token" not in k},
            )
            last_error = str(data.get("errorMsg") or data.get("msg") or last_error)
            _LOGGER.debug("Login with bizType=%s failed: %s", biz, last_error)
        raise LedvanceAuthError(last_error)

    async def async_refresh_token(self) -> None:
        """Refresh the access token; fall back to a fresh login."""
        if self.refresh_token:
            data = await self._http(
                "GET",
                self._refresh_url(),
                params={
                    "grant_type": "refresh_token",
                    "refresh_token": self.refresh_token,
                },
            )
            if data.get("access_token"):
                self._store_tokens(data)
                _LOGGER.debug("Token refreshed")
                return
            _LOGGER.debug("Refresh rejected (%s), logging in again", data)
        await self.async_login()

    async def _ensure_token(self) -> None:
        if not self.access_token:
            await self.async_login()
        elif time.time() >= self.expires_at - _EXPIRY_MARGIN:
            await self.async_refresh_token()

    async def _authed_call(
        self, namespace: str, name: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """Skill call with token handling and one retry after refresh."""
        async with self._lock:
            await self._ensure_token()
        try:
            return await self._skill_call(namespace, name, payload)
        except _TokenExpired:
            _LOGGER.debug("Access token rejected, refreshing and retrying once")
            async with self._lock:
                await self.async_refresh_token()
            try:
                return await self._skill_call(namespace, name, payload)
            except _TokenExpired as err:
                raise LedvanceAuthError(str(err)) from err

    # =====================================================================
    # Devices
    # =====================================================================
    @staticmethod
    def _parse_device(item: dict[str, Any]) -> LedvanceDevice:
        data = dict(item.get("data") or {})
        return LedvanceDevice(
            device_id=str(item["id"]),
            name=str(item.get("name") or item["id"]),
            category=str(item.get("ha_type") or item.get("dev_type") or "switch"),
            online=_truthy(data.get("online", True)),
            status=data,
        )

    async def async_get_devices(self) -> dict[str, LedvanceDevice]:
        """Return all devices keyed by device_id with fresh state.

        A full discovery is done on first call and every
        DISCOVERY_INTERVAL_SECONDS (the gateway rate-limits it); in between,
        each known device is queried individually.
        """
        now = time.time()
        if not self._devices or now - self._last_discovery >= DISCOVERY_INTERVAL_SECONDS:
            try:
                payload = await self._authed_call("discovery", "Discovery", {})
            except LedvanceApiError as err:
                if not self._devices:
                    raise
                _LOGGER.debug("Discovery failed (%s), using per-device queries", err)
            else:
                devices = [self._parse_device(d) for d in payload.get("devices", [])]
                self._devices = {d.device_id: d for d in devices}
                self._last_discovery = now
                return dict(self._devices)

        results = await asyncio.gather(
            *(self._query_device(dev) for dev in self._devices.values()),
            return_exceptions=True,
        )
        for res in results:
            if isinstance(res, (LedvanceAuthError, LedvanceConnectionError)):
                raise res
            if isinstance(res, Exception):
                _LOGGER.debug("Device query failed: %s", res)
        return dict(self._devices)

    async def _query_device(self, device: LedvanceDevice) -> None:
        payload = await self._authed_call(
            "query", "QueryDevice", {"devId": device.device_id, "value": 1}
        )
        data = payload.get("data")
        if isinstance(data, dict):
            device.status.update(data)
            if "online" in data:
                device.online = _truthy(data["online"])

    # =====================================================================
    # Commands
    # =====================================================================
    async def _control(self, device_id: str, action: str, value: Any) -> None:
        await self._authed_call(
            "control", action, {"devId": device_id, "value": value}
        )

    async def async_send_command(
        self, device_id: str, commands: dict[str, Any]
    ) -> None:
        """Send commands to a device.

        Supported keys: ``power`` (bool), ``brightness`` (1-255),
        ``color_temp_kelvin`` (int), ``rgb_color`` ((r, g, b)).
        """
        if "power" in commands and not commands["power"]:
            await self._control(device_id, "turnOnOff", 0)
            return

        if commands.get("power"):
            await self._control(device_id, "turnOnOff", 1)

        if "rgb_color" in commands:
            hue, sat, _ = _rgb_to_hsv_cloud(commands["rgb_color"])
            bright = round(int(commands.get("brightness", 255)) * 100 / 255)
            await self._control(
                device_id,
                "colorSet",
                {"hue": hue, "saturation": sat, "brightness": max(10, bright)},
            )
        elif "color_temp_kelvin" in commands:
            await self._control(
                device_id,
                "colorTemperatureSet",
                kelvin_to_tuya(commands["color_temp_kelvin"]),
            )
            if "brightness" in commands:
                await self._set_brightness(device_id, commands["brightness"])
        elif "brightness" in commands:
            await self._set_brightness(device_id, commands["brightness"])

    async def _set_brightness(self, device_id: str, brightness: int) -> None:
        percent = max(10, min(100, round(int(brightness) * 100 / 255)))
        await self._control(device_id, "brightnessSet", percent)
