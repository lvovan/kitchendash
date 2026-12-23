# KitchenDash Technical Specification

## 1. Scope

KitchenDash is a local dashboard for a 800×480 landscape Turing 5" smart screen connected to a Raspberry Pi 3. It is intended for a family of four and presents the next calendar events, time, weather, and optionally photos.

The implementation targets Pi 3 hardware and Debian 13 "Trixie", using Python 3.12+ (Python 3.13 on the Pi). No secrets or credentials belong in the repository.

## 2. Verified hardware and software

| Item | Finding |
|---|---|
| Host | Raspberry Pi 3 Model B Rev 1.2, 4 cores, 1 GB RAM |
| Operating system | Debian GNU/Linux 13 (Trixie), aarch64, kernel 6.18.65+rpt |
| Runtime | Python 3.13.5 |
| Host state | Time synchronized; Europe/Paris; Wi-Fi connected |
| Storage | 14 GB SD card, about 8.3 GB free |
| Display | Turing 5", USB serial, `/dev/ttyACM0`; USB ID `1d6b:0106`; serial `20080411` |
| Protocol | Rev C; 480×800 native panel, displayed in landscape as 800×480 |
| Existing use | `/dev/ttyACM0` is currently free; no dashboard process is configured |

The serial ID and USB ID identify the Rev C family in `turing-smart-screen-python`. The 5" subrevision is selected from the 480×800 native geometry.

**Power requirement:** the Pi has logged under-voltage and `vcgencmd get_throttled` returned `0x50005`. Before service deployment, use a known-good 5 V supply rated at least 2.5 A, with a USB cable suitable for power delivery. A powered USB hub is not a substitute for a stable Pi supply.

## 3. Functional requirements

1. Display 24-hour time and date at readable size.
2. Display up to three Outlook calendar events:
   - Count ongoing/upcoming events today/tomorrow. With three or more, show only the next three, with a `+` if more remain in that window. With two, show both and only the most recently completed event today if available. With one, show it, the following event through J+3 inclusive if available, and only the most recently completed event today if available.
   - Sort by start time.
   - Prefer all-day events first, then timed events.
   - Completed events are gray with an explicit completed label. If no events remain today/tomorrow, preserve the existing fallback of up to three most recently completed events today.
   - Show local start/end times, event title, and an explicit day label: Today, Tomorrow, Day after tomorrow, or weekday/date for J+3. All-day events retain an explicit all-day label.
   - Highlight the ongoing or next timed appointment in red with an explicit status; use the first all-day event only when no timed appointment is selected.
   - Emphasize active today's events with bold text; tomorrow's other events use normal-weight text. Keep explicit day/status labels so emphasis does not depend on color alone.
3. Display current weather for a configured location: short description, enlarged icon, blue-to-red temperature coloring, apparent temperature, and a six-hour chart of precipitation probability (%) and amount (mm).
4. Optionally cycle through a OneDrive photo page.
5. Future pages may be added and cycled every 15 seconds by default.
6. English and French labels must be configurable.
7. Switch themes automatically using sunrise and sunset for the configured location: light from sunrise (inclusive) until sunset, dark from sunset (inclusive) until the next sunrise.
8. Refresh the displayed image every 60 seconds by default, configurable through `display.refresh_seconds`.
9. Manage all user-editable settings through one `config.yaml` file, including the Outlook application ID, display, location, polling intervals, photo folder, and power settings.
10. Keep the Raspberry Pi and dashboard continuously awake while minimizing power use without compromising the clock, USB display, network access, or SSH.
11. Start the application automatically on every Raspberry Pi boot, without an interactive login, desktop session, or manual command.

## 4. System design

```text
systemd
  └─ kitchendash.service
       ├─ config.py + app.py (scheduled provider workers)
       ├─ graph.py
       ├─ weather.py
       ├─ render.py
       └─ display.py (bounded upstream Rev C adapter)
            └─ /dev/ttyACM0
```

The service will be a single Python process. It will poll providers on separate intervals and refresh the displayed image from cached data on the configured refresh interval. Provider polling is independent of image refresh, so refreshing the screen does not trigger extra network requests.

| Component | Poll interval | Cache |
|---|---|---|
| Image and clock | 60 seconds by default (`display.refresh_seconds`) | Latest provider state |
| Calendar | 60 seconds by default (`polling.calendar_seconds`) | 30 minutes of stale fallback |
| Weather | 30 minutes | 6 hours of stale fallback |
| Photos | 30 minutes; display 15 seconds/page | Local resized cache |
| USB reconnect | On error or serial change | Reopen serial |

## 5. Microsoft Graph authentication

Use an **Entra public-client application** registered for personal Microsoft accounts. The owner performs a one-time device-code sign-in on the Pi. Do not store a client secret.

Setup and sign-in (implementation target):

1. Register an application supporting personal Microsoft accounts, enable public-client/device-code authentication, and configure the delegated permissions below.
2. Put its Application (client) ID in `outlook.client_id` in the single config file. Use the `consumers` authority for outlook.com personal accounts. The client ID is not a secret; no Outlook password or client secret belongs in this file.
3. Run the application's sign-in command interactively as the service account, using that same config file. It prints a Microsoft verification URL and a short-lived device code.
4. Open that URL on a phone or computer, enter the code, sign into the intended outlook.com account, and approve calendar/photo access. No browser is required on the Pi.
5. MSAL saves token state under the service account, then refreshes it silently during normal operation. If consent is revoked or interaction is required, the dashboard shows a reauthentication-needed state and the owner repeats the sign-in command.

The token cache is generated authentication state, not a second user-editable configuration file. Never copy device codes, passwords, or tokens into `config.yaml`.

**Manual renewal frequency:** no scheduled manual renewal is expected during normal continuous operation. MSAL silently obtains new access tokens using the persisted refresh-token cache and saves replacement refresh tokens. This is not a permanent sign-in guarantee: Microsoft may require interactive sign-in following token expiration or revocation, account security changes, consent removal, prolonged inactivity, or loss of the local cache. The application must surface this state rather than promise a fixed number of days between prompts. See [Microsoft's refresh-token lifetime and revocation documentation](https://learn.microsoft.com/en-us/entra/identity-platform/refresh-tokens).

Required delegated scopes:

- `Calendars.Read`
- `Files.Read`
- `offline_access`
- `openid`
- `profile`

Authentication behavior:

- Use MSAL device-code flow.
- Store the token cache in `~/.config/kitchendash/msal-cache.bin` with mode `0600`.
- Make the configuration directory owned by the service account.
- Never place deployment configuration, tokens, cache files, or refresh data in git. A placeholder client ID may appear in the example configuration.
- Refresh tokens automatically; show a visible reauthentication-needed state after persistent failure.

Outlook events:

```http
GET https://graph.microsoft.com/v1.0/me/calendarView?
  startDateTime={local-day-start-Z}&
  endDateTime={J+4-local-midnight-Z}&
  $top=50&
  $orderby=start/dateTime&
  $select=subject,start,end,isAllDay
```

Request `Prefer: outlook.timezone="UTC"` and convert each event into the configured local time zone before filtering and labeling its day. The query window is today at local midnight through J+4 at local midnight (exclusive), converted to UTC with daylight-saving changes; one paginated query covers the conditional J+3 extension. Follow all pages before counting/selecting events according to section 3, and recompute selection on redraw and local midnight. Only today's completed events may be displayed. Compare absolute timestamps across repeated DST hours. The fetch interval is a positive integer in `polling.calendar_seconds` (default 60), independent of image refresh, applied automatically after a valid configuration save.

OneDrive photos:

- Configure `photos.folder_id` or `photos.folder_path`.
- Retrieve supported image types only.
- Download to a bounded cache (for example, 256 MB).
- Resize/crop to 800×480 before display.
- Skip unreadable or inappropriate-type items.
- Never log photo URLs or Graph response bodies.

## 6. Weather

Use Open-Meteo for Paris at a configurable latitude/longitude. No API key is required for the proposed endpoint.

Poll current conditions, apparent temperature, today's minimum/maximum, and hourly precipitation probability/amount at 30-minute intervals. Request Celsius, millimeters, and Unix timestamps; convert to the configured time zone with explicit offsets to preserve repeated DST hours. Render the next six forecast timestamps, probability bars and amounts below the hours. Missing measurements use `--`, never zero. Map WMO weather codes to a short localized label and simple enlarged icon (sun, cloud, rain, snow, storm, fog). Cache successful responses and render a stale-data marker after the cache age exceeds six hours.

Interpolate the temperature color from blue (-10°C), through cyan (10°C) and amber (25°C), to red (40°C), clamping outside these endpoints and using a contrast-adjusted light-theme palette. Show small apparent and minimum/maximum temperatures. Do not invent hourly/apparent values for older cached responses; display their unavailability until a successful fetch.

Sunrise and sunset times **must be obtained over the Internet from a free API**, not hard-coded or supplied manually. Use Open-Meteo's free non-commercial Forecast API (no API key) for this family dashboard, requesting daily `sunrise` and `sunset` for the configured location and time zone (`Europe/Paris` by default), including the following day. Retrieve them with the existing weather polling requests and cache the dated results for automatic theme switching during temporary outages. Do not treat cached values from another date as today's sunrise/sunset.

Example request (Paris):

```text
https://api.open-meteo.com/v1/forecast?latitude=48.8566&longitude=2.3522&daily=sunrise,sunset&timezone=Europe%2FParis&forecast_days=2
```

Follow the provider's [API documentation](https://open-meteo.com/en/docs) and [free-tier limits and attribution requirements](https://open-meteo.com/en/pricing); no paid subscription is required for this use.

## 7. Rendering

- Native composition size: 800×480 (width×height).
- RGB24 or XRGB/BMP as required by the Rev C driver.
- Pillow for composition and local fonts.
- Match mockup 17 (dark) and 18 (light): 190 px rounded Nunito clock, 25 px date, 23 px event titles, 21 px start/end ranges, enlarged icon and hourly weather chart. Shrink long temperature values or cross-midnight ranges to fit without hiding their values; titles may ellipsize.
- Text must be tested at 3 m. Reject any mockup whose 24-hour clock is not unambiguously readable.
- Use high contrast: target WCAG-like text contrast of at least 7:1.
- Bundle fonts and icon assets locally; no runtime web font dependency.
- `DPI-aware` sizing is unnecessary because the display is fixed.
- English and French strings come from a localization dictionary.
- Select the light or dark theme on startup and reevaluate at least once per minute using the configured location's sunrise/sunset times. Redraw the full page when the theme changes, including while a page remains visible. Respect the configured time zone and daylight-saving changes. Theme selection is independent of the fixed night-brightness schedule.

The service shall render and send a complete image every `display.refresh_seconds` (default 60). At the default interval, align refreshes to local minute boundaries so the clock changes on time. Page changes and sunrise/sunset theme transitions trigger an additional full refresh without waiting for the periodic interval. Partial display updates are optional and depend on confirming ROM revision support (`ROM > 88`) on the physical device.

## 8. Single-file configuration and page model

All user-editable configuration lives in `~/.config/kitchendash/config.yaml`, loaded with an optional `--config` path override. Do not require additional settings files or environment-variable overrides. Validate the file at startup; report invalid or missing required values explicitly. The running application applies valid configuration saves itself: every 10 seconds, independently of the display refresh, it compares the SHA-256 hash of the file content with the hash of the active configuration. When it differs, the file is validated and the dashboard restarts in-process with the new settings; no systemd watcher units are needed, and this covers atomic replacements, in-place writes, the service and direct CLI sessions alike. Invalid or missing saves are logged once without stopping the running dashboard; a later corrected save retries. Machine-wide `power` settings require rerunning the administrator installer and, for boot settings, a reboot. Token state and downloaded caches remain separate generated files with restricted permissions. An empty Outlook application ID is an explicit setup-needed state, not permission to display sample events. `config.example.yaml` is the authoritative complete configuration template.

Set `display.reverse: true` to rotate the entire USB image by 180 degrees for an upside-down mount; default `false` is normal landscape. Reuse the driver's reverse-landscape orientation, with no second renderer rotation. All pages remain logically 800×480 and cached PNGs retain their normal orientation. This setting is applied by the automatic in-process restart after a valid save.

```yaml
display:
  width: 800
  height: 480
  port: /dev/ttyACM0
  refresh_seconds: 60
  cycle_seconds: 15
  theme: auto  # Light between sunrise and sunset; dark otherwise.
  brightness: 80
  night_brightness: 25
  night_start: "22:00"
  night_end: "07:00"
  reverse: false  # true rotates the USB image 180 degrees for an upside-down mount.
  adaptive_brightness: false  # true follows daylight outside quiet hours.
  min_brightness: 45  # Adaptive floor; brightness is the daylight maximum.

pages:
  - family
  - weather_detail
  - photos

locale: en
location:
  name: "Paris"
  latitude: 48.8566
  longitude: 2.3522
  timezone: "Europe/Paris"
outlook:
  client_id: "YOUR_APPLICATION_CLIENT_ID"
  authority: "https://login.microsoftonline.com/consumers"
polling:
  calendar_seconds: 60
  weather_seconds: 1800
  photos_seconds: 1800
photos:
  enabled: true
  folder_path: "Pictures/KitchenDash"
power:
  prevent_sleep: true
  headless: true
  disable_unused_hdmi: true
  disable_unused_bluetooth: true
```

A 15-second cycle is configurable. Avoid cycling while the photo download or data refresh is in progress; keep the last complete frame until a new frame is ready.

`display.refresh_seconds` and all polling intervals must be positive integers. The 60-second default refresh remains active even when the page does not change; the carousel has its own independent interval.

## 9. Deployment

The administrator installation (`deploy/install-system.sh`) will:

1. Install packages into a project-local venv.
2. Pin application dependencies and the display-driver revision.
3. Add `70-kitchendash.rules` granting the service account access to `ttyACM0`.
4. Install `kitchendash.service` as a systemd unit (removing the obsolete `kitchendash-config.path` watcher units from older installations).
5. Enable the service for `multi-user.target` so it starts automatically on every boot under the dedicated service account, using the single configuration file and persisted token cache. Configure restart-with-backoff for application failures.
6. Disable graphical login or leave it disabled; the dashboard does not require X11.
7. Redirect logs to journald and restrict configuration/token permissions.

Boot must not depend on network availability or the USB screen being immediately ready: start the clock/offline state and retry provider/display connections as they become available. An existing valid token cache must allow unattended startup; if interactive authentication is required, show the reauthentication-needed state rather than blocking startup on an input prompt.

An unprivileged alternative (`deploy/install-user.sh`) installs a systemd user service enabled for `default.target` with `loginctl enable-linger`, also starting on boot without login. `--units-only` updates this unit on an existing installation without reinstalling dependencies. It uses the existing account's `dialout` permissions and cannot apply administrator-only OS power policies. Never run both installation modes against the same display.

Acceptance: after initial setup and authentication, reboot the Pi and verify that the enabled systemd service becomes active and the dashboard appears without a user login or manual start. Repeat with delayed network/USB availability and confirm automatic recovery.

### Always-on, low-power operation

- Prevent system suspend, hibernation, and idle sleep; keep the USB screen awake and use dimming rather than blanking it. Configure systemd sleep/idle policy during setup so the guarantee survives reboot.
- Run headless without a desktop session, compositor, or browser. Disable unused HDMI output and Bluetooth only when enabled in the single configuration file and confirmed unnecessary on this host.
- Retain Wi-Fi, SSH, time synchronization, and USB display power. Do not enable USB autosuspend for the screen or any power-saving change that interrupts these functions.
- Retain the operating system's supported dynamic CPU frequency scaling rather than forcing maximum performance or overclocking. Use scheduled waits rather than busy polling, reuse cached provider data, and avoid animations or per-second rendering.
- Send the USB screen only what changed: skip a redraw whose pixels are identical to the last frame sent, and write only the changed rectangle with the Rev C partial-bitmap command (a clock tick is about 4% of the 1.5 MB full frame). Send a full frame after (re)connecting, when more than half the screen changed, and at least hourly so a lost partial write cannot persist.
- While the screen is open, send a Rev C status query whenever it has had no traffic for 4 seconds: after the handshake the screen reboots itself after about 10 seconds of silence, which would force a USB re-enumeration, reconnect, and full-frame resend on every refresh.
- Use the brightness/night-brightness settings to reduce screen power without changing the sunrise/sunset theme policy.
- Optional adaptive brightness (`display.adaptive_brightness`, default `false`): outside quiet hours, interpolate Open-Meteo's 15-minute `shortwave_radiation` forecast (fetched with the regular weather poll, no extra requests) at the current time and map it logarithmically from about 2 W/m² (`display.min_brightness`, default 45) to 300 W/m² (`display.brightness`), in 5% steps. Quiet hours always use `display.night_brightness`, and the refresh schedule is unchanged. Do not extrapolate: when the cached forecast does not cover the current time, use `display.brightness`.
- Before implementation is accepted, check overnight uptime, SSH reachability, continuous display updates, and absence of suspend/USB disconnects. Measure idle power with the actual USB screen attached and verify no undervoltage/throttling; do not claim a wattage target without measurement.

Deployment and operating instructions are in `README.md`. Configuration and token caches are deliberately not included in the repository.

## 10. Failure behavior

| Failure | Behavior |
|---|---|
| Network down | Continue clock; show cached weather and calendar with stale timestamp |
| Graph unavailable | Calendar/photo page remains on last cache; no exception trace |
| Graph auth revoked | Show reauthentication message; retry backoff |
| Open-Meteo unavailable | Keep weather cache or show `Weather unavailable` |
| USB display disconnected | Retry serial opening at 5-second intervals; restore page |
| USB display reset | Reinitialize the Rev C comm object and redraw current page |
| Disk/full cache | Enforce cache quota before download |

## 11. Security and operations

- Run under a dedicated `kitchendash` system account.
- Read-only repository data; write only cache, logs, and token state.
- Do not log Calendar subjects, Graph URLs, photo metadata, or access tokens.
- Bind no administrative web service to the network.
- Keep SSH key-based authentication and firmware packages patched.
- Back up only non-secret config and installation docs.

The service will not contain or transmit the PuTTY private key. The key is used only to administer the Pi.

## 12. Risks and decisions

- **Pi 3 performance:** limited RAM/CPU; use a single process and bounded caches.
- **Undervoltage:** must be corrected before an outage test.
- **5" geometry:** verify native resolution with the live hardware before final implementation.
- **Graph tenant:** personal-account access may differ from organizational tenant policy; verify Entra app registration and Graph consent.
- **Photo privacy:** OneDrive photos are enabled in mockup scope, but implementation should default to an opt-in folder and cache only selected images.
- **Display protocol:** use the upstream Rev C implementation and pin a tested commit; the vendor protocol is not guaranteed stable.

## 13. Mockup acceptance

PNG mockups at exactly 800×480 are provided in `/mockups`. Mockup 11 uses bold Today events and normal-weight Tomorrow events; mockups 12–16 explore additional emphasis through borders, space, grouping, a timeline, and a filled card. The PNGs are design references, not proof of physical-distance readability. The implementation should preserve their visual hierarchy and undergo the physical readability check above.

## 14. Indoor air quality from IKEA ALPSTUGA (option 1, implemented)

Status: implemented with option 1 (DIRIGERA local API) and disabled by default. The device capabilities and access options below record the research behind that choice.

### Device capabilities

IKEA ALPSTUGA (E2495) is a USB-C powered indoor air-quality monitor, certified for Matter 1.3 over Thread; Bluetooth is used only for commissioning and does not broadcast readings. Through Matter it exposes:

| Measurement | Unit | Notes |
|---|---|---|
| CO₂ | ppm | Numeric value plus level indication (low/medium/high/critical) and peak measurement |
| PM2.5 | µg/m³ | Numeric value plus level indication and peak measurement |
| Temperature | °C | |
| Relative humidity | % | |
| Air Quality | enumerated summary | Overall air-quality state |

Constraints:

- No illuminance cluster is exposed (the device dims its own display internally), so it cannot feed `display.adaptive_brightness`.
- Only current values are exposed; any trend history must be recorded by KitchenDash.
- IKEA advises allowing up to 12 hours after power-up for the CO₂ reading to settle.

### Access options

The Raspberry Pi 3 has no IEEE 802.15.4 (Thread) radio, so it cannot reach the sensor directly. Readings must come through a hub or controller on the local network.

| # | Option | Prerequisites | Fit for this Pi |
|---|---|---|---|
| 1 | **IKEA DIRIGERA local API** (unofficial `dirigera` Python library; `get_environment_sensors()` lists ALPSTUGA with temperature, humidity, PM2.5 and CO₂) | ALPSTUGA paired to a DIRIGERA hub on the same LAN; hub IP address or `gw2-<id>.local`; one-time access token generated by pressing the hub's action button | **Recommended if a DIRIGERA exists.** Plain local HTTPS polling, no root, no extra hardware, no cloud. Risks: the API is undocumented and firmware may change it, and the token grants full hub control. |
| 2 | **Home Assistant REST API** (`GET /api/states/<entity_id>`) | ALPSTUGA already in Home Assistant through its Matter integration (which itself needs a Thread border router); Home Assistant reachable on the LAN; long-lived access token; entity IDs for each measurement | **Recommended if Home Assistant exists.** Documented, stable API with equally low load. The token grants Home Assistant access and must be scoped/stored like a secret. |
| 3 | **Matter controller on the Pi** (multi-admin share from the existing controller to a Matter server on the Pi) | An existing Thread border router (DIRIGERA, Apple TV/HomePod, Google Nest hub, Home Assistant Connect ZBT-1/ZBT-2…); working IPv6 and mDNS on the LAN (no RA guard); a pairing code from the current controller | **Not recommended.** Home Assistant's Matter server is now built on matter.js and uses about twice the memory of its predecessor; the Pi has about 900 MB of RAM, no container runtime, and a single-process design (section 12). |
| 4 | **Pi as its own Thread border router** (OpenThread Border Router with a USB radio co-processor dongle, plus a Matter server) | USB Thread RCP dongle; root installation of OTBR and system networking changes; IPv6 forwarding | **Not recommended.** It needs administrator access (sudo requires a password on this host), more RAM, and extra USB power on a supply that already reports undervoltage. |

Device state observed on the production Pi (read-only check, December 2026): Raspberry Pi OS arm64, 904 MB RAM (about 690 MB available), a global IPv6 address but no IPv6 default route, no Docker, and no mDNS browsing tools. Whether a DIRIGERA or Thread border router is present on the LAN was not checked.

### Implemented design

- **Provider:** `indoor.py` polls the hub every `polling.indoor_seconds` (default 120, minimum 30) through the `dirigera` library: `GET /v1/devices`, keeping the `environmentSensor` devices. It selects `indoor.sensor` (case-insensitive custom name) or, when empty, the only sensor reporting CO₂, else the only environment sensor; several matches are an error. It returns `temperature`, `humidity`, `co2` and `pm25`. Values outside plausible ranges (−40–85 °C, 0–100 %, 0–10000 ppm, 0–1000 µg/m³) are treated as missing; no value at all, or a sensor the hub reports as not reachable, is a failed poll, because the hub otherwise returns its last known values. The hub connection is reused between polls. Only read requests are sent.
- **Configuration:** `indoor.enabled` (default `false`), `indoor.host` (IP address or host name; no scheme, port or path; required when enabled) and `indoor.sensor`, plus `polling.indoor_seconds`, all documented in `config.example.yaml`.
- **Pairing:** `kitchendash dirigera-pair` performs the hub's PKCE authorization: it generates a 128-character verifier with `secrets` (the library's helper uses `random`), sends the challenge, prompts the owner to press the hub's action button, exchanges the code, and writes the token atomically to `dirigera-token` beside the config with mode 0600. The token is never printed or logged. The provider reads the file on every poll, so pairing or re-pairing needs no restart.
- **No stale values:** readings are held in memory only; `State.success` skips the disk cache for `indoor` and `State.load` never restores it, so nothing reappears after a restart or reload. `ProviderState.failures` counts consecutive failures. The line is hidden when there is no reading, after 3 consecutive failed polls (lenient: isolated failures within the worker's 30/60 s backoff are tolerated), immediately when the hub rejects the token (HTTP 401/403 or no token file), and whenever the last success is older than 3 poll intervals (this also covers a stalled worker). It reappears with the next successful poll. There is no stale footer warning for indoor values, and the rest of the dashboard is unaffected.
- **Errors:** provider errors are curated (`DIRIGERA hub unreachable`, `Indoor sensor offline`, `DIRIGERA request failed (HTTP n)`, `Unexpected DIRIGERA response` for schema changes, including pydantic validation errors); payloads, URLs and tokens are never logged. Auth errors ask for `dirigera-pair`.
- **Rendering:** one centred line under the date on the family page (y≈304, up to 490 px wide, 21 px shrinking to 14 px if needed): label, temperature, humidity, `CO₂ n ppm`, `PM2.5 n µg/m³`; values bold, labels and units muted, missing values omitted. CO₂ is green ≤ 1000 ppm, amber ≤ 1400, red above; PM2.5 green ≤ 15 µg/m³ (WHO 24-hour guideline), amber ≤ 35, red above. EN "Indoor", FR "Intérieur". The consecutive-failure count is part of the redraw identity, so hiding takes effect immediately; a value change redraws only the changed rectangle (section 9).
- **Dependencies:** `dirigera` 1.6.1 with `pydantic`/`pydantic-core`, `websocket-client`, `annotated-types`, `typing-extensions` and `typing-inspection`, pinned in `requirements.lock`. It is imported only when the provider runs; on the Pi 3 the import costs about 11 MB of RSS and 1.7 s once.
- **Security:** the hub uses a self-signed certificate; the library disables certificate verification and urllib3's insecure-request warnings process-wide on import. Address the hub only on the home LAN. The token grants full hub control and is stored like `msal-cache.bin`.
- **Not implemented:** the ventilation hint, the device's own level indications, a CO₂ trend, and the Home Assistant option.

References: [IKEA ALPSTUGA product page](https://www.ikea.com/se/en/p/alpstuga-air-quality-sensor-smart-50604187/), [Matter Alpha device profile](https://www.matteralpha.com/ikea-of-sweden/alpstuga-air-quality-monitor-p3329), [`dirigera` library](https://github.com/Leggin/dirigera), [OpenThread Border Router preparation](https://github.com/openthread/ot-docs/blob/main/site/en/guides/border-router/prepare.md).
