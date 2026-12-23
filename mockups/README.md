# Mockups

All dashboard screens are 800×480 pixels (landscape) for the Turing 5" panel.

## Agenda and weather refinements (17–18)

French dark/light alternatives retain the 2:1 hero split, using locally bundled
Nunito for a friendlier clock. Every appointment shows start and end times. The
completed appointment is gray and labeled Terminé; the next appointment is red
and labeled Prochain; tomorrow's appointment remains normal weight.

The enlarged weather illustration accompanies actual-temperature coloring mapped
continuously across -10°C (blue), 10°C (cyan), 25°C (amber), 40°C (red), with clamping
outside that range and an adapted contrast palette in light mode. The ramp marker
shows the current position. It is not a decorative multicolor number: changing
`data-temperature` changes its color via `family-weather.js`.

The six-hour chart uses bar heights for precipitation probability, labels each
probability and hour, and shows precipitation amounts in millimeters below the
hours. A smaller apparent-temperature reading appears above the chart.
All values are fictional design data; these pages make no API calls.

This changes mockups only. Showing past events and adding hourly/apparent weather
data to the running application would be a separate implementation change.
Nunito's SIL Open Font License is included under `assets/`.

## Today versus tomorrow

Mockups 11–16 share the same 2:1 clock/weather hero and sample events, making the agenda treatments directly comparable. Today's 18:30 dinner is still upcoming at the displayed 17:19; tomorrow's events remain normal weight and explicitly labeled.

| Mockup | Additional emphasis for today |
|---|---|
| 11 — Clock + weather hero | Bold today, normal weight tomorrow |
| 12 — Accent | Accent border, tinted background, and Today badge |
| 13 — Spotlight | Wider card and larger event title |
| 14 — Day groups | Separate today panel; compact tomorrow list |
| 15 — Timeline | Larger filled marker for today; outlined future markers |
| 16 — Filled | High-contrast filled today card |

The common hero and agenda styles live in `clock-weather.css`. All variants preserve chronological order and explicit day labels rather than relying solely on color.

- Open `index.html` for the gallery.
- Open each `NN-name.html` directly for exact-size rendering.
- `NN-name.png` is the browser screenshot of the corresponding HTML page.

Mockups use local CSS and Unicode symbols. The final implementation should replace symbols with bundled SVG/PNG assets if needed for consistent rendering on Linux. The HTML is reference-only and not intended to run on the Pi as the production UI.
