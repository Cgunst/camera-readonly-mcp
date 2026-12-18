# Read-only camera tools for Model Context Protocol

A Python standard-input/output server for inspecting camera settings without opening a video or audio stream. It delegates one fixed operation at a time to a separately administered local broker. It never accepts a password, address, path, or arbitrary vendor command from the client.

## Tools

Each tool takes one `camera` argument from the alias list supplied at startup. `list_cameras` is scoped to the selected alias rather than polling every device.

| Tool | Result |
| --- | --- |
| `list_cameras` | Identify the selected camera and its responding interface. |
| `device_info` | Report device versions, uptime and the current account role where available. |
| `stream_settings` | Read stream encoder settings without opening media. |
| `stream_capabilities` | Read supported encoder options and bounds. |
| `time_settings` | Read clock, time zone, synchronization settings and clock offset. |
| `day_night_state` | Read day/night and illumination status or configuration. |
| `detection_state` | Read current motion and classification states when available. |
| `performance` | Read available processor and encoder load counters. |

An absent measurement is not zero. Fields unsupported by the device or current account can be null. A configured time source does not prove synchronization. An authentication failure does not establish account privileges. Timestamps in the envelope describe the observation, not the camera clock.

## Boundaries

- The HTTPS adapter authenticates each new connection against an operator-provided SHA-256 digest of the entire leaf certificate. A changed certificate stops the read before any HTTP request on that connection. Re-verify through an independent trusted channel before replacing a pin.
- The ONVIF adapter uses bounded read operations. Neither adapter is a general command proxy. No events are subscribed to and no streams are fetched.
- The private launcher supplies a short-lived worker with its camera credentials. It owns the alias allowlist, locks and rate limit. A busy response is not a reason to bypass the launcher. The server does not require access to the credential store.
- No private launcher, credential mappings, real aliases, network layout or certificate pin are distributed here. The broker must be provisioned separately. The standard-input/output front end calls `/usr/bin/sudo -n /usr/local/bin/camera-v1 <operation> <alias>` and expects a JSON object with `operation`, `alias`, `status`, and `data`. Never grant a wildcard command.

## Development

The runtime uses the Python standard library only. Use Python 3.13. Run `python3 -B -m unittest -q` for the offline suite. The discovery fixture combines redacted protocol outcomes without device records. Protocol unit tests use constructed inputs, not raw device exports. With Gitleaks installed, run `git config core.hooksPath .githooks` to activate the pre-commit check.

Launch in an isolated Python process with `python3 -I -S -B server.py --live sample`, substituting one or more configured aliases. Initialization and tool enumeration do not contact any camera. Actual reads require the matching local broker.