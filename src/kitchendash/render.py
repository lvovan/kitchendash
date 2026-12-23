from __future__ import annotations

import io
import math
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .config import Config
from .graph import upcoming_events
from .state import ProviderState, stale
from .weather import automatic_theme, hourly_forecast, weather_kind

ASSETS = Path(__file__).parent / "assets"
WORDS = {
    "en": {
        "today": "Today",
        "tomorrow": "Tomorrow",
        "after_tomorrow": "Day after tomorrow",
        "all_day": "All day",
        "no_events": "No more events today or tomorrow",
        "untitled": "Untitled event",
        "setup": "Set outlook.client_id, then run sign-in",
        "signin": "Outlook sign-in required",
        "calendar_loading": "Loading calendar...",
        "calendar_error": "Calendar unavailable",
        "weather_error": "Weather unavailable",
        "weather_loading": "Loading weather...",
        "solar": "Sunrise/sunset unavailable - dark theme",
        "stale": "Cached",
        "photo_error": "Photos unavailable",
        "photo_empty": "No photos in the selected folder",
        "photo_loading": "Loading OneDrive photos...",
        "sunrise": "Sunrise",
        "sunset": "Sunset",
        "min": "Low",
        "max": "High",
        "clear": "Clear",
        "partly": "Partly cloudy",
        "cloudy": "Cloudy",
        "fog": "Fog",
        "rain": "Rain",
        "snow": "Snow",
        "storm": "Storm",
        "unknown": "Unknown",
        "updated": "Updated",
        "completed": "Ended",
        "next": "Next",
        "ongoing": "Ongoing",
        "feels_like": "Feels like",
        "rain_chart": "Rain: chance (%) / amount (mm)",
        "rain_unavailable": "Hourly rain unavailable",
        "weather_credit": "Weather: Open-Meteo (CC BY 4.0)",
        "indoor": "Indoor",
        "percent": "{:.0f}%",
    },
    "fr": {
        "today": "Aujourd'hui",
        "tomorrow": "Demain",
        "after_tomorrow": "Après-demain",
        "all_day": "Journée",
        "no_events": "Aucun autre événement aujourd'hui ou demain",
        "untitled": "Sans titre",
        "setup": "Configurer outlook.client_id puis lancer sign-in",
        "signin": "Connexion Outlook requise",
        "calendar_loading": "Chargement du calendrier...",
        "calendar_error": "Calendrier indisponible",
        "weather_error": "Météo indisponible",
        "weather_loading": "Chargement météo...",
        "solar": "Lever/coucher indisponible - thème sombre",
        "stale": "En cache",
        "photo_error": "Photos indisponibles",
        "photo_empty": "Aucune photo dans le dossier sélectionné",
        "photo_loading": "Chargement des photos OneDrive...",
        "sunrise": "Lever",
        "sunset": "Coucher",
        "min": "Min",
        "max": "Max",
        "clear": "Ciel dégagé",
        "partly": "Éclaircies",
        "cloudy": "Nuageux",
        "fog": "Brouillard",
        "rain": "Pluie",
        "snow": "Neige",
        "storm": "Orage",
        "unknown": "Inconnu",
        "updated": "Mise à jour",
        "completed": "Terminé",
        "next": "Prochain",
        "ongoing": "En cours",
        "feels_like": "Ressenti",
        "rain_chart": "Pluie : risque (%) / quantité (mm)",
        "rain_unavailable": "Pluie horaire indisponible",
        "weather_credit": "Météo : Open-Meteo (CC BY 4.0)",
        "indoor": "Intérieur",
        "percent": "{:.0f} %",
    },
}
WEEKDAYS = {
    "en": "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split(),
    "fr": "Lundi Mardi Mercredi Jeudi Vendredi Samedi Dimanche".split(),
}
MONTHS = {
    "en": (
        "January February March April May June July August September October November December"
    ).split(),
    "fr": (
        "janvier février mars avril mai juin juillet août septembre octobre novembre décembre"
    ).split(),
}
PALETTES = {
    "dark": {
        "bg": "#0b1524",
        "panel": "#15243a",
        "text": "#f7fbff",
        "muted": "#b3c2d5",
        "accent": "#65d4b1",
        "line": "#314056",
        "warning": "#ffd190",
        "past": "#8796ad",
        "next": "#ff9a9f",
        "next_bg": "#35212e",
        "rain": "#83caff",
    },
    "light": {
        "bg": "#edf3f7",
        "panel": "#ffffff",
        "text": "#17283b",
        "muted": "#465971",
        "accent": "#16644f",
        "line": "#c2d0db",
        "warning": "#854409",
        "past": "#687889",
        "next": "#b9253a",
        "next_bg": "#fff0f1",
        "rain": "#206fa8",
    },
}


@lru_cache(maxsize=64)
def font(size: int, bold: bool = False, weight: int | None = None) -> ImageFont.FreeTypeFont:
    result = ImageFont.truetype(str(ASSETS / "Nunito.ttf"), size)
    result.set_variation_by_axes([weight if weight is not None else 800 if bold else 500])
    return result


def temperature_color(value: float, light: bool = False) -> tuple[int, int, int]:
    stops = (-10, 10, 25, 40)
    colors = (
        ((27, 99, 154), (18, 111, 137), (135, 81, 11), (181, 46, 58))
        if light
        else ((114, 182, 255), (84, 204, 232), (243, 189, 99), (255, 118, 125))
    )
    value = max(stops[0], min(value, stops[-1]))
    for i, upper in enumerate(stops[1:]):
        if value <= upper:
            fraction = (value - stops[i]) / (upper - stops[i])
            return tuple(
                round(a + (b - a) * fraction) for a, b in zip(colors[i], colors[i + 1], strict=True)
            )
    return colors[-1]


# Indoor air bands: inclusive upper limits for good and moderate; above the second is poor.
# CO2 in ppm; PM2.5 in µg/m³ (WHO 24 h guideline 15).
CO2_BANDS = (1000, 1400)
PM25_BANDS = (15, 35)
# Lenient hiding: tolerate isolated failed polls, never show older readings.
INDOOR_MAX_FAILURES = 3
INDOOR_MAX_AGE_POLLS = 3


def band_color(value: float, bands: tuple[int, int], palette: dict) -> str:
    if value <= bands[0]:
        return palette["accent"]
    if value <= bands[1]:
        return palette["warning"]
    return palette["next"]


def indoor_reading(state: ProviderState | None, now: datetime, interval: int) -> dict | None:
    """Current indoor values, or None whenever they might be outdated."""
    if (
        state is None
        or not state.data
        or state.auth_required
        or state.failures >= INDOOR_MAX_FAILURES
        or stale(state, now, interval * INDOOR_MAX_AGE_POLLS)
    ):
        return None
    return state.data


def fit_text(draw, value: str, max_width: int, size: int, bold=False) -> str:
    if draw.textlength(value, font=font(size, bold)) <= max_width:
        return value
    while value and draw.textlength(value + "…", font=font(size, bold)) > max_width:
        value = value[:-1]
    return value.rstrip() + "…"


def text(draw, xy, value, size, color, *, bold=False, width=None, anchor="lt"):
    if width is not None:
        value = fit_text(draw, str(value), width, size, bold)
    draw.text(xy, str(value), font=font(size, bold), fill=color, anchor=anchor)


def weather_icon(draw, center, kind, palette, scale=1):
    x, y = center
    sun = "#edac3a" if palette is PALETTES["light"] else "#ffd175"
    cloud = "#8fa6c3" if palette is PALETTES["light"] else "#c3d6ed"
    if kind in ("clear", "partly"):
        radius = 15 * scale
        for angle in range(0, 360, 45):
            rad = math.radians(angle)
            draw.line(
                (
                    x + math.cos(rad) * radius * 1.4,
                    y + math.sin(rad) * radius * 1.4,
                    x + math.cos(rad) * radius * 1.8,
                    y + math.sin(rad) * radius * 1.8,
                ),
                fill=sun,
                width=max(2, int(3 * scale)),
            )
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=sun)
    if kind in ("partly", "cloudy", "rain", "snow", "storm", "fog"):
        cy = y + (9 if kind == "partly" else 0) * scale
        draw.rounded_rectangle(
            (x - 26 * scale, cy, x + 28 * scale, cy + 21 * scale), radius=10 * scale, fill=cloud
        )
        draw.ellipse((x - 15 * scale, cy - 16 * scale, x + 12 * scale, cy + 13 * scale), fill=cloud)
        draw.ellipse((x + 1 * scale, cy - 7 * scale, x + 25 * scale, cy + 14 * scale), fill=cloud)
        if kind in ("rain", "snow"):
            for dx in (-15, 2, 19):
                if kind == "rain":
                    draw.line(
                        (x + dx * scale, cy + 29 * scale, x + (dx - 4) * scale, cy + 38 * scale),
                        fill="#65a9e8",
                        width=max(2, int(3 * scale)),
                    )
                else:
                    draw.ellipse(
                        (
                            x + (dx - 2) * scale,
                            cy + 29 * scale,
                            x + (dx + 2) * scale,
                            cy + 33 * scale,
                        ),
                        fill=cloud,
                    )
        if kind == "storm":
            draw.polygon(
                [
                    (x + 3 * scale, cy + 20 * scale),
                    (x - 7 * scale, cy + 36 * scale),
                    (x + 2 * scale, cy + 34 * scale),
                    (x - 3 * scale, cy + 47 * scale),
                    (x + 14 * scale, cy + 27 * scale),
                    (x + 5 * scale, cy + 28 * scale),
                ],
                fill=sun,
            )
        if kind == "fog":
            for dy in (28, 36):
                draw.line(
                    (x - 28 * scale, cy + dy * scale, x + 28 * scale, cy + dy * scale),
                    fill=cloud,
                    width=max(2, int(3 * scale)),
                )
    if kind == "unknown":
        text(draw, (x, y), "?", int(38 * scale), palette["muted"], anchor="mm")


class Renderer:
    def __init__(self, config: Config):
        self.config = config
        self.words = WORDS[config.locale]

    def render(self, now: datetime, states: dict[str, ProviderState], *, page="family", photo=0):
        theme, solar_known = automatic_theme(self.config, states["weather"].data, now)
        p = PALETTES[theme]
        image = Image.new("RGB", (800, 480), p["bg"])
        draw = ImageDraw.Draw(image)
        if page == "photos":
            self._photo(image, now, states["photos"], photo, p)
        elif page == "weather_detail":
            self._weather_page(draw, now, states["weather"], p)
        else:
            self._hero(draw, now, states["weather"], p)
            self._indoor(draw, now, states.get("indoor"), p)
            self._agenda(draw, now, states["calendar"], p)
        draw = ImageDraw.Draw(image)
        warnings = []
        if not solar_known:
            warnings.append(self.words["solar"])
        for name, age in (("calendar", 1800), ("weather", 21600)):
            state = states[name]
            if state.data and (state.error or stale(state, now, age)):
                stamp = (
                    state.updated.astimezone(now.tzinfo).strftime("%H:%M") if state.updated else "?"
                )
                warnings.append(f"{self.words['stale']} {name} {stamp}")
        if states["calendar"].auth_required and states["calendar"].data:
            warnings.append(self.words["signin"])
        footer = " · ".join(warnings) if warnings else self.words["weather_credit"]
        text(draw, (24, 462), footer, 14, p["warning"] if warnings else p["muted"], width=752)
        return image

    def _hero(self, draw, now, weather, p):
        clock = now.strftime("%H:%M")
        size = 190
        tracking = -9
        while sum(font(size, weight=900).getlength(c) for c in clock) + tracking * 4 > 490:
            size -= 1
        digits = font(size, weight=900)
        width = sum(digits.getlength(c) for c in clock) + tracking * 4
        box = digits.getbbox(clock, anchor="ls")
        baseline = 145 - (box[1] + box[3]) / 2
        x = 274 - width / 2
        for character in clock:
            draw.text((x, baseline), character, font=digits, fill=p["text"], anchor="ls")
            x += digits.getlength(character) + tracking
        day = WEEKDAYS[self.config.locale][now.weekday()]
        month = MONTHS[self.config.locale][now.month - 1]
        date = f"{day} {now.day} {month} {now.year}"
        text(draw, (274, 267), date, 25, p["muted"], width=490, anchor="mm")
        draw.line((525, 20, 525, 322), fill=p["line"], width=1)
        if not weather.data:
            text(draw, (660, 90), "--°", 89, p["text"], bold=True, anchor="mm")
            key = "weather_error" if weather.error else "weather_loading"
            text(draw, (544, 153), self.words[key], 17, p["muted"], width=232)
            return
        data = weather.data
        kind = weather_kind(data["code"])
        text(
            draw,
            (544, 23),
            f"{self.config.location.name} · {self.words[kind]}",
            16,
            p["muted"],
            bold=True,
            width=232,
        )
        weather_icon(draw, (585, 78), kind, p, 1.1 if kind == "storm" else 1.35)
        value = f"{data['temperature']:.0f}°"
        size = 89
        while draw.textlength(value, font=font(size, True)) > 136:
            size -= 1
        text(
            draw,
            (776, 87),
            value,
            size,
            temperature_color(data["temperature"], p is PALETTES["light"]),
            bold=True,
            anchor="rm",
        )
        today = data["days"].get(now.date().isoformat())
        apparent = data.get("apparent_temperature")
        feels = "--" if apparent is None else f"{apparent:.0f}"
        summary = f"{self.words['feels_like']} {feels}°"
        if today:
            summary += (
                f" · {self.words['min'].lower()} {today['min']:.0f}°"
                f" / {self.words['max'].lower()} {today['max']:.0f}°"
            )
        size = 17
        while draw.textlength(summary, font=font(size)) > 232 and size > 12:
            size -= 1
        text(draw, (544, 136), summary, size, p["muted"], width=232)
        for offset in range(230):
            draw.line(
                (544 + offset, 162, 544 + offset, 165),
                fill=temperature_color(-10 + 50 * offset / 229),
            )
        marker = 544 + round((max(-10, min(data["temperature"], 40)) + 10) / 50 * 229)
        draw.line((marker, 159, marker, 168), fill=p["text"], width=3)
        self._rain_chart(draw, now, data, p)

    def _indoor(self, draw, now, state, p):
        data = indoor_reading(state, now, self.config.polling.indoor_seconds)
        if data is None:
            return
        # (text, colour, bold): values stand out, labels and units stay quiet.
        separator = (" · ", p["muted"], False)
        parts = [[(self.words["indoor"], p["muted"], False)]]
        if data["temperature"] is not None:
            parts.append([(f"{data['temperature']:.0f}°", p["text"], True)])
        if data["humidity"] is not None:
            parts.append([(self.words["percent"].format(data["humidity"]), p["text"], True)])
        for key, label, unit, bands in (
            ("co2", "CO₂ ", " ppm", CO2_BANDS),
            ("pm25", "PM2.5 ", " µg/m³", PM25_BANDS),
        ):
            if data[key] is not None:
                parts.append(
                    [
                        (label, p["muted"], False),
                        (f"{data[key]:.0f}", band_color(data[key], bands, p), True),
                        (unit, p["muted"], False),
                    ]
                )
        segments = parts[0]
        for part in parts[1:]:
            segments = [*segments, separator, *part]

        def width(size):
            return sum(draw.textlength(s, font=font(size, bold)) for s, _, bold in segments)

        size = 21
        while size > 14 and width(size) > 490:
            size -= 1
        x = 274 - width(size) / 2
        for value, color, bold in segments:
            text(draw, (x, 304), value, size, color, bold=bold, anchor="lm")
            x += draw.textlength(value, font=font(size, bold))

    def _rain_chart(self, draw, now, data, p):
        text(draw, (544, 178), self.words["rain_chart"], 13, p["muted"], bold=True, width=232)
        hours = hourly_forecast(data, now)
        if not hours:
            text(draw, (544, 228), self.words["rain_unavailable"], 16, p["muted"], width=232)
            return
        for y in (234, 256):
            draw.line((544, y, 776, y), fill=p["line"])
        for i, hour in enumerate(hours):
            x = 544 + (i + 0.5) * 232 / 6
            chance, amount = hour["probability"], hour["precipitation"]
            risk = "--" if chance is None else f"{chance:.0f}%"
            text(draw, (x, 195), risk, 13, p["rain"], bold=True, anchor="mt")
            if chance:
                height = max(1, round(44 * chance / 100))
                draw.rounded_rectangle(
                    (x - 9, 256 - height, x + 9, 256), radius=min(3, height / 2), fill=p["rain"]
                )
            stamp = datetime.fromisoformat(hour["time"]).astimezone(now.tzinfo)
            text(draw, (x, 266), stamp.strftime("%Hh"), 13, p["muted"], bold=True, anchor="mt")
            value = "--" if amount is None else f"{amount:.1f}"
            if self.config.locale == "fr":
                value = value.replace(".", ",")
            text(draw, (x, 288), value, 14, p["text"], bold=True, anchor="mt")

    def _agenda(self, draw, now, state, p):
        draw.rounded_rectangle((24, 338, 776, 456), radius=20, fill=p["panel"], outline=p["line"])
        if state.auth_required:
            message = self.words["signin"] if self.config.outlook.client_id else self.words["setup"]
        elif state.data is None:
            message = self.words["calendar_error" if state.error else "calendar_loading"]
        else:
            message = ""
        events = upcoming_events(state.data, now, include_past=True)
        if not events:
            text(
                draw,
                (400, 397),
                message or self.words["no_events"],
                26,
                p["warning"] if message else p["muted"],
                anchor="mm",
            )
            return
        for i, event in enumerate(events):
            x = 24 + i * 251
            color = p["past"] if event["past"] else p["next"] if event["next"] else p["text"]
            if event["next"]:
                draw.rounded_rectangle((x + 1, 339, x + 249, 455), radius=18, fill=p["next_bg"])
                draw.line((x + 8, 340, x + 243, 340), fill=p["next"], width=3)
            if i:
                draw.line((x, 339, x, 455), fill=p["line"])
            bold = not event["past"] and (event["today"] or event["next"])
            offset = (event["day"] - now.date()).days
            if offset < 3:
                day = self.words[("today", "tomorrow", "after_tomorrow")[offset]]
            else:
                date_format = "%d/%m" if self.config.locale == "fr" else "%m/%d"
                weekday = WEEKDAYS[self.config.locale][event["day"].weekday()]
                day = f"{weekday} {event['day'].strftime(date_format)}"
            if event["past"]:
                day += f" · {self.words['completed']}"
            elif event["next"]:
                day += f" · {self.words['ongoing' if event['ongoing'] else 'next']}"
            date_prefix = "%d/%m " if self.config.locale == "fr" else "%m/%d "
            end_format = (
                "%H:%M"
                if event["local_start"].date() == event["local_end"].date()
                else date_prefix + "%H:%M"
            )
            times = (
                self.words["all_day"]
                if event["all_day"]
                else f"{event['local_start']:%H:%M} – {event['local_end'].strftime(end_format)}"
            )
            text(
                draw,
                (x + 16, 354),
                day,
                14,
                color if event["past"] or event["next"] else p["muted"],
                bold=bold,
                width=188 if event["more_after"] else 216,
            )
            if event["more_after"]:
                text(draw, (x + 234, 350), "+", 24, p["text"], bold=True, anchor="rt")
            text(
                draw,
                (x + 16, 379),
                event["title"] or self.words["untitled"],
                23,
                color,
                bold=bold,
                width=216,
            )
            size = 21
            while draw.textlength(times, font=font(size, bold)) > 216:
                size -= 1
            text(
                draw,
                (x + 16, 412),
                times,
                size,
                color if event["past"] or event["next"] else p["muted"],
                bold=bold,
                width=216,
            )

    def _weather_page(self, draw, now, state, p):
        text(draw, (28, 28), now.strftime("%H:%M"), 62, p["text"], bold=True)
        text(draw, (772, 44), self.config.location.name, 32, p["muted"], anchor="rt")
        if not state.data:
            text(
                draw,
                (400, 250),
                self.words["weather_error" if state.error else "weather_loading"],
                32,
                p["warning"],
                anchor="mm",
            )
            return
        data = state.data
        kind = weather_kind(data["code"])
        weather_icon(draw, (150, 214), kind, p, 2.4)
        text(draw, (350, 148), f"{data['temperature']:.0f}°", 116, p["text"], bold=True)
        text(draw, (350, 276), self.words[kind], 34, p["muted"])
        today = data["days"].get(now.date().isoformat(), {})

        def solar_label(key):
            value = today.get(key)
            if value is None:
                return "--:--"
            stamp = datetime.fromisoformat(value)
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=now.tzinfo)
            return stamp.astimezone(now.tzinfo).strftime("%H:%M")

        for i, (key, value) in enumerate(
            (
                ("min", f"{today.get('min', '--')}°"),
                ("max", f"{today.get('max', '--')}°"),
                ("sunrise", solar_label("sunrise")),
                ("sunset", solar_label("sunset")),
            )
        ):
            x = 28 + i * 192
            text(draw, (x, 360), self.words[key], 22, p["muted"])
            text(draw, (x, 397), value, 30, p["text"], bold=True)

    def _photo(self, image, now, state, index, p):
        draw = ImageDraw.Draw(image)
        files = (state.data or {}).get("files", [])
        if not files:
            key = "photo_error" if state.error else "photo_empty" if state.data else "photo_loading"
            text(draw, (400, 240), self.words[key], 30, p["muted"], anchor="mm")
        else:
            name = Path(files[index % len(files)]).name
            path = self.config.state_dir / "photos" / name
            try:
                with Image.open(path) as photo:
                    image.paste(photo.convert("RGB"))
            except OSError:
                text(draw, (400, 240), self.words["photo_error"], 30, p["warning"], anchor="mm")
            draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((20, 20, 187, 83), radius=12, fill="#0b1524")
        text(draw, (103, 51), now.strftime("%H:%M"), 43, "#ffffff", bold=True, anchor="mm")

    @staticmethod
    def png(image) -> bytes:
        stream = io.BytesIO()
        image.save(stream, format="PNG")
        return stream.getvalue()
