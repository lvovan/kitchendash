from __future__ import annotations

import io
import json
import logging
import re
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from threading import Event
from urllib.parse import quote, urlparse

import msal
import requests
from filelock import FileLock, Timeout
from PIL import Image, ImageOps, UnidentifiedImageError

from .config import Config
from .state import ProviderError, atomic_write

logger = logging.getLogger(__name__)
GRAPH = "https://graph.microsoft.com/v1.0/"


def signin_error(payload: dict, stage: str) -> ProviderError:
    code = payload.get("error", "unknown_error")
    if not isinstance(code, str) or not re.fullmatch(r"[a-z_]{1,80}", code):
        code = "unknown_error"
    description = payload.get("error_description", "")
    description = description if isinstance(description, str) else ""
    aadsts = sorted(set(re.findall(r"AADSTS[0-9]{4,10}", description)))
    codes = ", ".join([code, *aadsts])
    hint = "Check the app registration and try sign-in again."
    if ("AADSTS70002" in aadsts and "mobile" in description.lower()) or "AADSTS7000218" in aadsts:
        hint = (
            "In Entra App registrations > Authentication, enable Allow public client flows "
            "and add the Mobile and desktop applications platform. Do not create a client secret."
        )
    elif "AADSTS700016" in aadsts or "AADSTS50194" in aadsts:
        hint = "Check the Application (client) ID and support for personal Microsoft accounts."
    elif code == "invalid_scope":
        hint = "Check delegated Microsoft Graph permissions: Calendars.Read and Files.Read."
    elif code in ("authorization_declined", "expired_token"):
        hint = "Run sign-in again and complete Microsoft consent before the code expires."
    return ProviderError(f"Microsoft {stage} ({codes}). {hint}", auth=True)


class BoundedSession(requests.Session):
    def request(self, method, url, **kwargs):
        kwargs.setdefault("timeout", (5, 20))
        return super().request(method, url, **kwargs)


class Graph:
    def __init__(self, config: Config):
        self.config = config
        self.session = BoundedSession()
        self.scopes = ["Calendars.Read"]
        if config.photos.enabled:
            self.scopes.append("Files.Read")
        self.cache = msal.SerializableTokenCache()
        self.app: msal.PublicClientApplication | None = None
        config.token_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.lock = FileLock(str(config.token_path) + ".lock", timeout=5, mode=0o600)

    def _client(self):
        if not self.config.outlook.client_id:
            raise ProviderError("Outlook setup required", auth=True)
        if self.app is None:
            self.app = msal.PublicClientApplication(
                self.config.outlook.client_id,
                authority=self.config.outlook.authority,
                token_cache=self.cache,
                http_client=self.session,
                enable_pii_log=False,
            )
        return self.app

    def _reload(self):
        if self.config.token_path.exists():
            try:
                self.cache.deserialize(self.config.token_path.read_text(encoding="utf-8"))
            except (ValueError, KeyError, TypeError) as exc:
                raise ProviderError(
                    "Outlook token cache is invalid; sign in again", auth=True
                ) from exc

    def _save(self):
        if self.cache.has_state_changed:
            atomic_write(self.config.token_path, self.cache.serialize().encode("utf-8"))

    def token(self, *, force: bool = False) -> str:
        try:
            with self.lock:
                self._reload()
                app = self._client()
                accounts = app.get_accounts()
                if not accounts:
                    raise ProviderError("Outlook sign-in required", auth=True)
                result = app.acquire_token_silent_with_error(
                    self.scopes,
                    account=accounts[0],
                    force_refresh=force,
                )
                self._save()
                if result and "access_token" in result:
                    return result["access_token"]
                if result and result.get("error") in ("temporarily_unavailable", "server_error"):
                    raise ProviderError("Outlook authentication temporarily unavailable")
                raise ProviderError("Outlook sign-in required", auth=True)
        except requests.RequestException as exc:
            raise ProviderError("Cannot reach Microsoft sign-in") from exc
        except Timeout as exc:
            raise ProviderError("Outlook sign-in is in progress") from exc

    def signin(self, output=print) -> None:
        try:
            with self.lock:
                # A successful sign-in replaces, rather than appends to, the active account.
                # Keep the existing on-disk cache intact if the owner cancels/fails sign-in.
                self.cache = msal.SerializableTokenCache()
                self.app = None
                app = self._client()
                flow = app.initiate_device_flow(scopes=self.scopes)
                if "user_code" not in flow:
                    raise signin_error(flow, "could not start device sign-in")
                output(flow["message"])
                result = app.acquire_token_by_device_flow(flow)
                if "access_token" not in result:
                    raise signin_error(result, "sign-in failed")
                self._save()
                for name in ("calendar", "photos"):
                    (self.config.state_dir / f"{name}.json").unlink(missing_ok=True)
        except requests.RequestException as exc:
            raise ProviderError("Cannot reach Microsoft sign-in") from exc
        except Timeout as exc:
            raise ProviderError("Stop the service before running sign-in") from exc

    def get(self, path: str, *, params=None, headers=None, stream=False):
        url = path if path.startswith("https://") else GRAPH + path
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.netloc != "graph.microsoft.com":
            raise ProviderError("Microsoft returned an invalid pagination URL")
        for force in (False, True):
            token = self.token(force=force)
            try:
                response = self.session.get(
                    url,
                    params=params,
                    headers={"Authorization": f"Bearer {token}", **(headers or {})},
                    stream=stream,
                )
            except requests.RequestException as exc:
                raise ProviderError("Microsoft Graph unavailable") from exc
            if response.status_code == 401:
                response.close()
                if force:
                    raise ProviderError("Outlook sign-in required", auth=True)
                continue
            if response.status_code >= 400:
                status = response.status_code
                retry = response.headers.get("Retry-After", "0")
                response.close()
                raise ProviderError(
                    f"Microsoft Graph request failed (HTTP {status})",
                    retry_after=min(int(retry), 3600) if retry.isdigit() else 0,
                )
            return response
        raise ProviderError("Outlook sign-in required", auth=True)

    def items(self, path: str, *, params=None, headers=None):
        for _ in range(100):
            with self.get(path, params=params, headers=headers) as response:
                try:
                    payload = response.json()
                    items = payload["value"]
                    if not isinstance(items, list) or any(not isinstance(i, dict) for i in items):
                        raise ValueError("Invalid collection")
                    yield from items
                    path = payload.get("@odata.nextLink")
                except (ValueError, KeyError, TypeError) as exc:
                    raise ProviderError("Microsoft Graph returned invalid data") from exc
            if not path:
                return
            params = None
        raise ProviderError("Microsoft Graph pagination limit reached")


def calendar_window(now: datetime) -> tuple[datetime, datetime]:
    start = datetime.combine(now.date(), time.min, tzinfo=now.tzinfo)
    end = datetime.combine(now.date() + timedelta(days=4), time.min, tzinfo=now.tzinfo)
    return start.astimezone(UTC), end.astimezone(UTC)


def graph_datetime(value: dict) -> datetime:
    # Calendar responses are explicitly requested in UTC.
    parsed = datetime.fromisoformat(value["dateTime"].replace("Z", "+00:00"))
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed


def graph_all_day(value: dict, timezone) -> datetime:
    # Graph reports all-day boundaries as floating midnights labelled UTC, not instants.
    day = datetime.fromisoformat(value["dateTime"].replace("Z", "+00:00")).date()
    return datetime.combine(day, time.min, tzinfo=timezone)


def fetch_calendar(config: Config, graph: Graph) -> dict:
    now = datetime.now(config.timezone)
    start, end = calendar_window(now)
    events = []
    for event in graph.items(
        "me/calendarView",
        params={
            "startDateTime": start.isoformat(),
            "endDateTime": end.isoformat(),
            "$top": 50,
            "$orderby": "start/dateTime",
            "$select": "subject,start,end,isAllDay,isCancelled",
        },
        headers={"Prefer": 'outlook.timezone="UTC"'},
    ):
        try:
            if event.get("isCancelled"):
                continue
            all_day = bool(event.get("isAllDay"))
            if all_day:
                start_at = graph_all_day(event["start"], config.timezone)
                end_at = graph_all_day(event["end"], config.timezone)
            else:
                start_at = graph_datetime(event["start"])
                end_at = graph_datetime(event["end"])
            events.append(
                {
                    "title": event.get("subject") or "",
                    "start": start_at.isoformat(),
                    "end": end_at.isoformat(),
                    "all_day": all_day,
                }
            )
        except (ValueError, KeyError, TypeError) as exc:
            raise ProviderError("Calendar returned an invalid event") from exc
    return {"events": events}


def upcoming_events(data: dict | None, now: datetime, *, include_past=False) -> list[dict]:
    result = []
    completed = []
    midnight = datetime.combine(now.date(), time.min, tzinfo=now.tzinfo)
    current = now.timestamp()
    tomorrow = now.date() + timedelta(days=1)
    horizon = now.date() + timedelta(days=3)
    for event in (data or {}).get("events", []):
        start = datetime.fromisoformat(event["start"]).astimezone(now.tzinfo)
        end = datetime.fromisoformat(event["end"]).astimezone(now.tzinfo)
        if end.timestamp() <= midnight.timestamp() or start.date() > horizon:
            continue
        day = max(start.date(), now.date())
        item = {
            **event,
            "local_start": start,
            "local_end": end,
            "today": day == now.date(),
            "day": day,
            "past": end.timestamp() <= current,
            "ongoing": not event["all_day"] and start.timestamp() <= current < end.timestamp(),
            "next": False,
            "more_after": False,
        }
        (completed if item["past"] else result).append(item)

    def order(event):
        return (event["day"], not event["all_day"], event["local_start"].timestamp())

    result.sort(key=order)
    near = [event for event in result if event["day"] <= tomorrow]
    has_more = len(near) > 3
    if len(near) == 1:
        result = near + [event for event in result if event["day"] > tomorrow][:1]
    else:
        result = near[:3]
    timed = [e for e in result if not e["all_day"]]
    following = min(timed, key=lambda e: e["local_start"].timestamp(), default=None)
    if following is None and result:
        following = result[0]
    if following is not None:
        following["next"] = True
    if include_past:
        completed.sort(key=lambda e: e["local_end"].timestamp(), reverse=True)
        past_limit = 3 if not near else 1 if len(near) < 3 else 0
        result.extend(completed[:past_limit])
        result.sort(key=order)
    if result:
        result[-1]["more_after"] = has_more
    return result


def fetch_photos(config: Config, graph: Graph, stop: Event | None = None) -> dict:
    directory = config.state_dir / "photos"
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    if config.photos.folder_id:
        folder = "me/drive/items/" + quote(config.photos.folder_id, safe="")
    else:
        folder = "me/drive/root:/" + quote(config.photos.folder_path.strip("/"), safe="/") + ":"
    selected = []
    used = 0
    limit = config.photos.cache_mb * 1024 * 1024
    for item in graph.items(
        folder + "/children",
        params={
            "$top": 100,
            "$select": "id,file,lastModifiedDateTime",
        },
    ):
        if stop is not None and stop.is_set():
            # A reloaded configuration may already have a new worker using this cache.
            raise ProviderError("Photo sync cancelled")
        if item.get("file", {}).get("mimeType") not in ("image/jpeg", "image/png", "image/webp"):
            continue
        item_id = item.get("id", "")
        if not item_id:
            raise ProviderError("OneDrive returned an invalid photo identifier")
        name = re.sub(r"[^a-zA-Z0-9_-]", "_", item_id)[:140] + ".jpg"
        path = directory / name
        stamp = item.get("lastModifiedDateTime", "")
        metadata = path.with_suffix(".json")
        try:
            try:
                cached = json.loads(metadata.read_text()) if metadata.exists() else {}
                if not isinstance(cached, dict):
                    raise ValueError("Invalid photo metadata")
            except ValueError:
                logger.warning("Invalid photo cache metadata; downloading a fresh image")
                cached = {}
            if not path.exists() or cached.get("modified") != stamp:
                with graph.get(
                    "me/drive/items/" + quote(item_id, safe="") + "/content", stream=True
                ) as response:
                    content = bytearray()
                    for chunk in response.iter_content(64 * 1024):
                        content.extend(chunk)
                        if len(content) > 12 * 1024 * 1024:
                            raise ValueError("Image exceeds download limit")
                with Image.open(io.BytesIO(content)) as original:
                    if original.width * original.height > 20_000_000:
                        raise ValueError("Image exceeds pixel limit")
                    # Decode JPEGs at reduced resolution before copies/conversion on the 1 GB Pi.
                    original.draft("RGB", (1600, 960))
                    original.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
                    image = ImageOps.fit(
                        ImageOps.exif_transpose(original).convert("RGB"),
                        (800, 480),
                        method=Image.Resampling.LANCZOS,
                    )
                    output = io.BytesIO()
                    image.save(output, format="JPEG", quality=88)
                    encoded = output.getvalue()
                if stop is not None and stop.is_set():
                    raise ProviderError("Photo sync cancelled")
                if used + len(encoded) > limit:
                    break
                previous_size = path.stat().st_size if path.exists() else 0
                _make_room(directory, len(encoded) - previous_size, limit, set(selected) | {name})
                atomic_write(path, encoded)
                atomic_write(metadata, json.dumps({"modified": stamp}).encode())
            size = path.stat().st_size
            if used + size > limit:
                break
            used += size
            selected.append(name)
        except (UnidentifiedImageError, Image.DecompressionBombError, ValueError):
            logger.warning("Skipping unsupported or oversized OneDrive image")
        except requests.RequestException as exc:
            raise ProviderError("Photo download interrupted") from exc
        if len(selected) >= config.photos.max_items:
            break
    if stop is not None and stop.is_set():
        raise ProviderError("Photo sync cancelled")
    for old in directory.glob("*.jpg"):
        if old.name not in selected:
            old.unlink(missing_ok=True)
            old.with_suffix(".json").unlink(missing_ok=True)
    return {"files": selected}


def _make_room(directory: Path, incoming: int, limit: int, keep: set[str]):
    sizes = {}
    for path in directory.glob("*.jpg"):
        try:
            stat = path.stat()
        except FileNotFoundError:
            continue
        sizes[path] = (stat.st_mtime, stat.st_size)
    total = sum(size for _, size in sizes.values())
    for path in sorted(sizes, key=lambda p: sizes[p][0]):
        if total + incoming <= limit:
            return
        if path.name not in keep:
            total -= sizes[path][1]
            path.unlink(missing_ok=True)
            path.with_suffix(".json").unlink(missing_ok=True)
    if total + incoming > limit:
        raise ProviderError("Photo cache quota exceeded")
