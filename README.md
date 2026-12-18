# Ledvance SMART+ Cloud

Home Assistant custom integration for LEDVANCE SMART+ devices via the cloud.
Only your SMART+ account email, password and region are needed - no IP addresses, local keys or Tuya IoT keys.

> Uses an unofficial cloud gateway; endpoints are isolated in `const.py` / `api.py` in case they change.

## Installation

**HACS:** HACS -> Integrations -> menu -> Custom repositories -> add `https://github.com/erikgeiger1998/ledvance-ha` (type: Integration), install, restart.

**Manual:** copy `custom_components/ledvance_cloud/` to `/config/custom_components/ledvance_cloud/` and restart Home Assistant.

Then: Settings -> Devices & Services -> Add Integration -> "Ledvance SMART+ Cloud".

## Debug logging

```yaml
logger:
  default: warning
  logs:
    custom_components.ledvance_cloud: debug
```

## Authentication (sessionid)

The integration authenticates like the SMART+ app: with the `sessionid` (JWT) header sent to `eucloud.ledvanceiot.com`.
Enter that value (and optionally the `appid`) when adding the integration. No IP addresses, `local_key` values or Tuya developer keys are needed.
When the session expires, Home Assistant asks for a new one (reauth).

**Status:** devices and their state are read; controlling them (turning lights on/off, dimming) is not implemented yet because the app's control request has not been captured.
