# Ledvance SMART+ Cloud

Home Assistant custom integration for LEDVANCE SMART+ devices via the cloud.
Only your SMART+ account email, password and region are needed - no IP addresses, local keys or Tuya IoT keys.

> Uses an unofficial cloud gateway; endpoints are isolated in `const.py` / `api.py` in case they change.

## Installation

**HACS:** HACS -> Integrations -> menu -> Custom repositories -> add `https://github.com/erikgeiger1998/ledvance-homeassistant` (type: Integration), install, restart.

**Manual:** copy `custom_components/ledvance_cloud/` to `/config/custom_components/ledvance_cloud/` and restart Home Assistant.

Then: Settings -> Devices & Services -> Add Integration -> "Ledvance SMART+ Cloud".

## Debug logging

```yaml
logger:
  default: warning
  logs:
    custom_components.ledvance_cloud: debug
```

## Authentication

Sign in with your LEDVANCE SMART+ email and password (the same login the app uses; the protocol follows the MIT-licensed
[hass-ledvance](https://github.com/buggedcom/hass-ledvance), see `NOTICE`). No IP addresses, `local_key` values or Tuya developer keys are needed.
Devices are controlled through the cloud by device ID. If the password changes, Home Assistant asks for it again (reauth).
