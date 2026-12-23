# KitchenDash

Dashboard for a kitchen Turing Smart Screen driven by a Raspberry Pi.

## Features

- 800x480 landscape layout: two-thirds large 24-hour clock, one-third weather.
- Up to three Outlook events (primarily today/tomorrow, extending to J+3 when needed)
  with start/end times; completed events gray,
  ongoing/next appointment red, bold today and regular tomorrow, EN/FR.
- Rounded Nunito clock and light/dark layouts matching mockups 17/18.
- Large weather icon, temperature-dependent blue-to-red color, apparent temperature,
  and six-hour precipitation probability (%) / amount (mm) chart.
- Optional indoor temperature, humidity, CO₂ and PM2.5 line from an IKEA ALPSTUGA
  (via a DIRIGERA hub), with colour-coded air-quality bands; hidden rather than stale.
- Free Open-Meteo weather and Internet-provided sunrise/sunset for automatic light/dark themes.
- Configurable minute refresh and optional 15-second weather/photo page carousel.
- Cached offline operation, bounded photo storage, USB reconnection, and systemd boot startup.
- Pillow rendering with bundled fonts and vector-drawn weather icons; no browser on the Pi.

## Install on the Pi

Requires Python 3.12+, `venv`, and USB serial access (the account must be in `dialout`).
On Raspberry Pi OS/Debian, install `python3-venv` if `python3 -m venv` reports it missing.
Dependencies and the GPL-licensed Rev C driver are pinned; license notices are included.

For an unprivileged user with `dialout` access, copy this source tree to a permanent
directory on the Pi, then run:

```sh
sh deploy/install-user.sh
```

This installs a user systemd service and enables lingering so it starts at boot
without an SSH/desktop login. If `loginctl enable-linger` is denied, an administrator
must run `sudo loginctl enable-linger USERNAME` and then rerun the installer.

The recommended dedicated-account system installation is available at
`deploy/install-system.sh`. Place the application at `/opt/kitchendash` and run the
script as root. It creates the service account, installs the USB rule, enables boot
startup, and applies the power settings in that account's config. Do not run both
the user and system services against the same display. For migration, stop/disable
the user service first and move configuration/token state securely to the system
account rather than authenticating as root.

The current Pi deployment uses the boot-persistent user installation at
`/home/admin/kitchendash`, with configuration at
`/home/admin/.config/kitchendash/config.yaml`. Live weather and the USB frame
transport work before Outlook setup. The system-wide power-policy installer has
not been applied because this SSH account requires a password for sudo.

### Single configuration file

The installer copies `config.example.yaml` to `~/.config/kitchendash/config.yaml`
without overwriting an existing file. Edit **only this file** for settings.
The running dashboard applies valid saves automatically. Every 10 seconds,
independently of the display refresh, it compares a SHA-256 hash of the file with
the hash of the active configuration; when it differs, the new file is validated and the
dashboard restarts in-process with the new settings. This works the same for the
systemd service and direct CLI `run` / `--output-only` sessions, and handles
editors that atomically replace the file. Invalid/missing configuration is logged
once and leaves the running dashboard unchanged; save a corrected file to try again.

| Setting | Default / behavior |
|---|---|
| `locale` | `en` or `fr` |
| `display.refresh_seconds` | `60`; redraw from cached data, with an additional clock refresh every minute |
| `display.cycle_seconds` | `15`; independent page-change timer |
| `pages` | `[family]`; add `weather_detail` and/or `photos` to rotate |
| `display.theme` | `auto` (Internet sunrise/sunset); optional `light` / `dark` override |
| `display.reverse` | `false`; set `true` to rotate the entire USB image **180°** for an upside-down screen |
| `display.brightness` / `display.night_brightness` | `80` / `25` percent (1–100); night level applies between `display.night_start` and `display.night_end` (`22:00`–`07:00`) |
| `display.adaptive_brightness` | `false`; set `true` to follow daylight outside quiet hours (see below) |
| `display.min_brightness` | `45`; adaptive-brightness floor (1–100, not above `display.brightness`) |
| `location` | Paris coordinates and `Europe/Paris`; controls weather, dates and event times |
| `outlook.client_id` | Your public-client app ID; empty shows an explicit setup-needed state |
| `photos.folder_path` | `Pictures/KitchenDash`; only direct JPEG/PNG/WebP children are selected |
| `photos.enabled` | `true`; disable if calendar-only access is desired |
| `polling.calendar_seconds` | `60`; positive integer seconds between calendar fetches; applied automatically within 10 seconds of a valid save |
| `polling` | Calendar 60s, weather/photos 1800s, indoor 120s (minimum 30); independently configurable from image refresh |
| `indoor.enabled` / `indoor.host` / `indoor.sensor` | `false` / `""` / `""`; DIRIGERA hub address and sensor name for the indoor line (see below) |
| `power` | Administrator-applied always-on/headless/unused HDMI/Bluetooth policies |

Authentication tokens and caches are generated state, not extra settings files.
Never put tokens or an Outlook password in the config, repository, or logs.
`config.example.yaml` documents every setting and its allowed values in a comment
above the field.

### Adaptive brightness

With `display.adaptive_brightness: true`, brightness outside quiet hours follows
how bright it is outdoors at `location`. The regular weather poll also requests
Open-Meteo's 15-minute `shortwave_radiation` forecast (sunlight in W/m², clouds
included). Each minute the dashboard interpolates it at the current time and maps it
on a logarithmic scale: about 2 W/m² (dusk) or less gives `display.min_brightness`, and
300 W/m² or more gives `display.brightness`, in 5% steps. The floor keeps the screen
readable in a lamp-lit room after sunset. Quiet hours always use
`display.night_brightness`, and the redraw schedule is unchanged. A brightness
change sends only a tiny brightness command. Each weather fetch caches the forecast
through the end of tomorrow; once the cached forecast no longer covers the current time
(last successful fetch before yesterday), it uses `display.brightness`.

```yaml
display:
  brightness: 80
  adaptive_brightness: true
  min_brightness: 45
```

For an upside-down mount, change the existing section to include:

```yaml
display:
  reverse: true
```

The driver rotates every page once; this does not change screen resolution or the
logical orientation of rendered PNGs. Set `false` for the normal mount.

For an existing user installation, install/update just the systemd units without
reinstalling dependencies or changing config/authentication:

```sh
sh ~/kitchendash/deploy/install-user.sh --units-only
```

The service is enabled at boot. Inspect rejected saves with
`journalctl _SYSTEMD_USER_UNIT=kitchendash.service -n 20 --no-pager`.
This also works on the Pi's volatile system journal, where `journalctl --user`
may show no entries. For the dedicated system installation, use
`journalctl -u kitchendash.service -n 20 --no-pager`.
Administrator-applied `power` settings still require the administrator installer;
restarting the app alone cannot change machine-wide OS power policies.

### Indoor air quality (IKEA ALPSTUGA, optional)

An IKEA ALPSTUGA (or another IKEA environment sensor) paired to an IKEA **DIRIGERA**
hub adds one line under the date: `Indoor 21° · 45% · CO₂ 820 ppm · PM2.5 4 µg/m³`.
CO₂ is green up to 1000 ppm, amber up to 1400 and red above; PM2.5 is green up to
15 µg/m³ (WHO 24-hour guideline), amber up to 35 and red above. Values the sensor does
not report are omitted. CO₂ readings can take hours to settle after the sensor is installed.

1. Pair the sensor with DIRIGERA in the IKEA Home smart app, and reserve the hub's IP
   address in your router (or use a local host name that resolves to it).
2. Set `indoor.host` (and `indoor.sensor`, the app's sensor name, if the hub has several
   environment sensors), save, then on the Pi run and follow the prompt to press the
   hub's action button:

   ```sh
   ~/kitchendash/.venv/bin/kitchendash dirigera-pair
   ```

3. Set `indoor.enabled: true` and save. No restart is needed.

The token is saved beside the config as `dirigera-token` (owner-only) and is never
printed or logged; it grants full control of the hub, so treat it like a password.
KitchenDash only reads devices. DIRIGERA's local API is unofficial (accessed through the
community `dirigera` library) and its self-signed certificate is not verified, so use the
hub only on the home network; a hub firmware update can break the integration, which
then simply hides the line.

Readings are kept in memory only, never cached to disk. The line disappears after three
failed reads in a row, at once if the hub rejects the token, and whenever the last
reading is older than three `polling.indoor_seconds` intervals; it returns with the next
successful read. No stale indoor value is ever shown.

### Connect outlook.com (one-time, owner action)

1. In Microsoft Entra app registrations, register a **public client** supporting
   **personal Microsoft accounts**. Enable **Allow public client flows** in Authentication.
   Add the **Mobile and desktop applications** platform with the Microsoft native-client
   redirect URI `https://login.microsoftonline.com/common/oauth2/nativeclient` offered by
   the portal. The device-code flow itself does not use a redirect URI, but the platform
   registration explicitly identifies this as a native/public client.
2. Add delegated Microsoft Graph permissions `Calendars.Read` and, for photos,
   `Files.Read`. MSAL requests `openid`, `profile`, and `offline_access` automatically;
   do not configure a client secret or use a web/SPA-only registration.
3. Paste the Application (client) ID into `outlook.client_id` in the config. Keep
   `authority: https://login.microsoftonline.com/consumers`.
4. As the account running the service, run:

   ```sh
   systemctl --user stop kitchendash
   ~/kitchendash/.venv/bin/kitchendash sign-in
   systemctl --user start kitchendash
   ```

   Adjust `~/kitchendash` to your install directory. For the system service, use
   `sudo systemctl stop kitchendash`, then
   `sudo -u kitchendash /opt/kitchendash/.venv/bin/kitchendash sign-in`, then start it again.
5. On a phone/computer, open the Microsoft URL printed in your terminal, enter its
   short-lived code, sign into the intended outlook.com account, and consent.

The daemon **never** launches an interactive sign-in. MSAL saves its token cache
beside the config as `msal-cache.bin` (owner-only permissions), refreshes silently,
and keeps that cache through reboots/upgrades. Manual renewal has no fixed schedule;
revocation, account security changes, prolonged inactivity or cache loss can require
another sign-in. Cached calendar data is visibly marked if refresh fails.

Without an application ID and consent, the clock and live weather still work;
calendar/photos are not fabricated. The dashboard explicitly asks for Outlook setup.

Calendar fetching and screen redraws use independent timers. Both default to 60
seconds; the service redraws when fresh calendar data arrives, without waiting for
the next screen refresh. Microsoft/Outlook synchronization can add some latency.
Agenda selection counts ongoing/upcoming events today and tomorrow:

- **Three or more:** show only the next three; a `+` on the last card means more
  events remain today/tomorrow. Exactly three does not show a `+`.
- **Two:** show those two and, if available, only the last completed event from today.
- **One:** show it, the following event through **J+3 inclusive** if available,
  and only the last completed event from today if available. Dates beyond tomorrow
  are explicitly labeled, not called Tomorrow.

Completed events remain gray; yesterday is excluded. Without any remaining event
today/tomorrow, the existing behavior is unchanged: show up to the three latest
completed events from today. Missing events never generate placeholder appointments.
Graph retrieves today through J+3 in one paginated query per configured fetch, then
selection is recomputed locally on each redraw, including after midnight.
The ongoing timed appointment, or otherwise the next timed appointment, is red
(an all-day event is highlighted only if no timed appointment is selected).
Timed events show start/end; all-day entries retain an explicit all-day label.
Check `kitchendash status` for the last successful calendar fetch.

To change the calendar interval, edit this section in the **existing** config,
without replacing the other settings, then save (applied automatically within 10 seconds):

```yaml
polling:
  calendar_seconds: 60
```

Weather shows the next six hourly forecast timestamps in the configured time zone,
including after midnight. Bars represent rain probability, with forecast millimeters
below the hours (not a daily total). Missing measurements show `--`, never an invented
zero. Temperature colors interpolate from blue at -10°C through cyan/amber to red
at 40°C, clamped outside that range; lighter/darker palettes preserve theme contrast.
Existing cached weather without the new fields remains usable until the next fetch,
with an explicit unavailable hourly chart and `--` apparent temperature.

If sign-in fails with `invalid_client` / `AADSTS70002` and says the app must be marked
as **mobile**, check those public-client/platform settings, save the app registration,
allow a few minutes for propagation, and retry. Do not add a client secret. The CLI
reports Microsoft's error codes and a setup hint without logging the raw response,
device code, credentials or application identifiers.

### Power and boot

The **user installer cannot change privileged OS power settings**. The system
installer reads `power` from the same config, masks sleep/hibernate targets, selects
headless boot, and optionally disables unused Bluetooth and HDMI on the next boot.
It backs up `/boot/firmware/cmdline.txt` before editing HDMI flags. These machine-wide
settings require root; inspect them before applying them on a shared Pi. Changing
an installed power policy requires rerunning the administrator installer; setting
a flag false does not automatically undo prior system-wide changes.

To apply only the power policies to the current user installation, an administrator
can run (after reviewing `power` in the same config):

```sh
sudo /home/admin/kitchendash/.venv/bin/python /home/admin/kitchendash/deploy/power-policy.py /home/admin/.config/kitchendash/config.yaml
```

Boot/headless/HDMI changes take effect after the next administrator-initiated reboot;
the installer does not reboot the Pi itself.

The app never requests sleep or screen blanking, sleeps between scheduled work,
uses OS dynamic CPU frequency scaling, and dims the still-visible USB screen at
night (and, optionally, when it is dark outside; see Adaptive brightness). The clock
is redrawn on each minute boundary, independently of provider polling and even when
`display.refresh_seconds` is longer. Each minute sends a full frame so a missed
partial update cannot leave an older time on screen. Other redraws send only changed
rectangles or skip identical pixels; reconnects and large changes also send a full
frame. Full frames use more USB traffic and power than partial updates. Between
frames it sends a tiny status query every 4 seconds: after the handshake the Rev C
screen reboots itself after ~10 seconds without traffic, which otherwise caused a
USB disconnect, reconnect and full-frame resend every minute.
Wi-Fi/SSH are retained. The USB rule disables autosuspend for the display.
Keep the Pi's 5V supply stable: undervoltage cannot be fixed in software.

### Operations

```sh
systemctl --user status kitchendash
journalctl --user -u kitchendash -n 40 --no-pager
~/kitchendash/.venv/bin/kitchendash status
~/kitchendash/.venv/bin/kitchendash render /tmp/kitchendash-preview.png --fetch-weather
```

For the system install, omit `--user` and use `sudo` for systemctl/journalctl and
the service account for CLI commands. Runtime state defaults to
`~/.local/state/kitchendash/`: restricted provider caches, photo cache and sanitized
status files. `run --output-only` also writes the current frame to `last-frame.png`
(the USB service does not, to limit SD card writes). It contains private
calendar/photo data: do not expose it through a network server or commit it.

### Failure behavior

- Missing network: show the clock and cached values with stale-data timestamps
  (indoor readings are hidden instead).
- Missing/expired authentication: show sign-in required, do not prompt from the service.
- Missing valid solar times for today's date: use dark theme and display a warning;
  never invent sunrise/sunset or reuse another day's times.
- USB not ready/disconnected: retry every five seconds with bounded handshakes.
- Crash: systemd restarts after ten seconds. Logs exclude event subjects, tokens,
  photo names and signed download URLs.

## Development

```sh
python -m venv .venv
python -m pip install -e ".[dev]"
python -m pytest -q
python -m ruff check src tests deploy/power-policy.py
python -m build --wheel
```

Use the virtual environment's Python (activate it first, or invoke its full path).
On Windows the executable is `.venv\Scripts\python.exe`; on Linux `.venv/bin/python`.
`kitchendash --config config.example.yaml run --output-only` exercises the continuous
renderer without USB; stop with Ctrl+C. Use a private `storage.state_dir` for previews.

The driver is pinned to upstream commit `36ebc0a87729d7142bde2d3147e6fad5414bd75f`.
See [third-party notices](THIRD_PARTY_NOTICES.md) and the [GPL license](LICENSE).

- [Technical specification](specs/technical-spec.md)
- [Mockup gallery](mockups/index.html)
