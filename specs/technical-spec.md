# KitchenDash Technical Specification

## 1. Scope

KitchenDash is a local dashboard for a 800×480 landscape Turing 5" smart screen connected to a Raspberry Pi 3. It is intended for a family of four and presents the next calendar events, time, weather, and optionally photos.

The implementation shall be designed for Pi 3 hardware and Debian 13 "Trixie". This document defines the implementation target; it does not require secrets or credentials in the repository.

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
2. Display the next three Outlook calendar events:
   - Include only Today and Tomorrow.
   - Sort by start time.
   - Prefer all-day events first, then timed events.
   - Show local time, event title, and a Today/Tomorrow label.
3. Display current weather for a configured location: short description, temperature, and simple icon.
4. Optionally cycle through a OneDrive photo page.
5. Future pages may be added and cycled every 15 seconds by default.
6. English and French labels must be configurable.

## 4. System design

```text
systemd
  └─ kitchendash.service
       ├─ config/provider.py
       ├─ graph_client.py
       ├─ weather.py
       ├─ renderer.py
       └─ display_rev_c.py
            └─ /dev/ttyACM0
```

The service will be a single Python process. It will poll providers on separate intervals and render cached data only when provider state or time changes.

| Component | Poll interval | Cache |
|---|---|---|
| Clock | 1 second; render at minute or second change | None |
| Calendar | 5 minutes | 30 minutes of stale fallback |
| Weather | 30 minutes | 6 hours of stale fallback |
| Photos | 30 minutes; display 15 seconds/page | Local resized cache |
| USB reconnect | On error or serial change | Reopen serial |

## 5. Microsoft Graph authentication

Use an **Entra public-client application** registered for personal Microsoft accounts. The owner performs a one-time device-code sign-in on the Pi. Do not store a client secret.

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
- Never place client IDs, tokens, cache files, or refresh data in git.
- Refresh tokens automatically; show a visible reauthentication-needed state after persistent failure.

Outlook events:

```http
GET https://graph.microsoft.com/v1.0/me/calendarView?
  startDateTime={local-day-start-Z}&
  endDateTime={tomorrow-end-Z}&
  $top=50&
  $orderby=start/dateTime&
  $select=subject,start,end,isAllDay
```

Use `Prefer: outlook.timezone="Europe/Paris"` and filter to the next 3 events that have not ended. Calendar retrieval can be deleted or replaced without the rest of the service changing.

OneDrive photos:

- Configure `photos.folder_id` or `photos.folder_path`.
- Retrieve supported image types only.
- Download to a bounded cache (for example, 256 MB).
- Resize/crop to 800×480 before display.
- Skip unreadable or inappropriate-type items.
- Never log photo URLs or Graph response bodies.

## 6. Weather

Use Open-Meteo for Paris at a configurable latitude/longitude. No API key is required for the proposed endpoint.

Poll current conditions and today's minimum/maximum at 30-minute intervals. Map WMO weather codes to a short localized label and simple icon (sun, cloud, rain, snow, storm, fog). Cache successful responses and render a stale-data marker after the cache age exceeds six hours.

## 7. Rendering

- Native composition size: 800×480 (width×height).
- RGB24 or XRGB/BMP as required by the Rev C driver.
- Pillow for composition and local fonts.
- Minimum clock height: 140 px; date 30 px; event title 24 px.
- Text must be tested at 3 m. Reject any mockup whose 24-hour clock is not unambiguously readable.
- Use high contrast: target WCAG-like text contrast of at least 7:1.
- Bundle fonts and icon assets locally; no runtime web font dependency.
- `DPI-aware` sizing is unnecessary because the display is fixed.
- English and French strings come from a localization dictionary.

The service should initially use one complete-page render per minute and a full render for page changes. Partial display updates are optional and depend on confirming ROM revision support (`ROM > 88`) on the physical device.

## 8. Page model

```yaml
display:
  width: 800
  height: 480
  port: /dev/ttyACM0
  cycle_seconds: 15
  brightness: 80
  night_brightness: 25
  night_start: "22:00"
  night_end: "07:00"

pages:
  - family
  - weather_detail
  - photos

locale: en
location:
  name: "Paris"
  latitude: 48.8566
  longitude: 2.3522
calendar:
  today_count: 3
photos:
  enabled: true
  folder_path: "Pictures/KitchenDash"
```

A 15-second cycle is configurable. Avoid cycling while the photo download or data refresh is in progress; keep the last complete frame until a new frame is ready.

## 9. Deployment

Later implementation will:

1. Install packages into a project-local venv.
2. Pin application dependencies and the display-driver revision.
3. Add `70-kitchendash.rules` granting the service account access to `ttyACM0`.
4. Install `kitchendash.service` as a systemd unit.
5. Start the service on boot and configure restart-with-backoff.
6. Disable graphical login or leave it disabled; the dashboard does not require X11.
7. Redirect logs to journald and restrict configuration/token permissions.

No mutation is included in this planning phase. The current Pi was only read via SSH.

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

Ten PNG mockups at exactly 800×480 are provided in `/mockups`. The PNGs are design reference only. The implementation should preserve the visual hierarchy and accessibility tested in them.
