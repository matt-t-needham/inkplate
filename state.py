"""Mutable state: config.json, event log, device check-in log.

Everything lives under config.DATA_DIR (a bind mount in Docker). Writes are
atomic (tmp + os.replace) per the bix-demucs convention. ndjson logs are
self-capping: on append, if the file exceeds the line cap it is rewritten
keeping the newest half — no cron needed.
"""

import json
import logging
import os
import threading
import time
from pathlib import Path

import config
import planner_source
import screens

log = logging.getLogger("inkplate.state")

# Re-entrant: update_config/mutate hold it across load-change-save and
# save_config takes it again inside.
_lock = threading.RLock()

ROTATIONS = (0, 90, 180, 270)
# What hangs on the portrait daily screen's washing line (DECISIONS §39):
# the animal print and the day's photo, or two photos. The first is the default.
LINE_PICTURES = ("print_photo", "two_photos")

DEFAULT_CONFIG = {
    # How long the device deep-sleeps between refreshes: wake slots every
    # refresh_minutes from refresh_anchor (local "HH:MM"), restarting at the
    # anchor each day (renderer.slot_window).
    "refresh_minutes": config.DEFAULT_REFRESH_MINUTES,
    "refresh_anchor": config.DEFAULT_REFRESH_ANCHOR,
    # Which screen renderer produces the frame (key into screens.SCREENS).
    "screen": screens.DEFAULT_SCREEN,
    # The card the bingo screen draws: a planner card id
    # (planner_source.CARD_ID) chosen on the pane, or None for the example
    # card (DECISIONS §35). Old bingo_owner/bingo_size keys are dropped on load.
    "bingo_card": None,
    # How the panel is hung: degrees it is turned clockwise from its native
    # landscape. 90/270 render the screen portrait (1200x1600) and the
    # renderer turns the frame back, so the device always receives 1600x1200
    # and the firmware never knows. Portrait is the primary hanging, so 90
    # is the default; if it comes out upside down on the wall, use 270.
    "rotation": 90,
    # Which portrait arrangement to use when rotated (screens.PORTRAIT_LAYOUTS).
    "portrait_layout": screens.DEFAULT_PORTRAIT_LAYOUT,
    # The portrait daily line's pictures: one of LINE_PICTURES. Landscape
    # and the dashboard always draw the print.
    "line_pictures": LINE_PICTURES[0],
    # Tethered mode: device skips deep sleep and polls fast. For bring-up.
    "tethered": False,
    "tethered_poll_seconds": config.DEFAULT_TETHERED_POLL_SECONDS,
    # Weather location (editable in the pane).
    "latitude": config.DEFAULT_LATITUDE,
    "longitude": config.DEFAULT_LONGITUDE,
    "location_name": config.DEFAULT_LOCATION_NAME,
    # Snow report (seasonal): its own location, independent of the weather's.
    "show_snow": True,
    "snow_latitude": config.DEFAULT_SNOW_LATITUDE,
    "snow_longitude": config.DEFAULT_SNOW_LONGITUDE,
    "snow_location_name": config.DEFAULT_SNOW_LOCATION_NAME,
    # Sequence offset for the pane's "next animal" button (layout testing) —
    # advances the deterministic pick.
    "animal_offset": 0,
    # How often the animal changes, in days (1 = daily). Independent
    # of refresh_minutes, which governs how often the panel itself redraws —
    # the weather wants the hourly refresh, these do not.
    "animal_period_days": 1,
    # Commons file titles of animal images vetoed from the pane — never
    # picked again (the animal itself stays in rotation, via another plate).
    "vetoed_images": [],
    # Per-image rotation (clockwise degrees, keyed by Commons file title)
    # for plates scanned sideways. Only non-zero entries are kept.
    "image_rotations": {},
    # Per-image placement inside an art box (dragged on the pane or the review page):
    # {Commons file title: {art layout: {"x", "y", "scale"}}}, the layout
    # being a screens.art_box key ("landscape", "hero", ...); see
    # screens.normalize_placement. Only non-automatic entries are kept.
    "image_placements": {},
    # Commons file titles marked reviewed on the review page: a reviewed
    # upcoming image is the one that hangs on its day.
    "reviewed_images": [],
    # Monotonic content version. The device compares this against the version
    # it stored in RTC memory to decide whether to redraw (a redraw costs ~20s
    # and visible flashing, so unchanged content must never trigger one).
    "image_version": 1,
}


def _config_path() -> Path:
    return config.DATA_DIR / "config.json"


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(content)
    os.replace(tmp, path)


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    try:
        on_disk = json.loads(_config_path().read_text())
        # Merge so new keys added in code get defaults without migration.
        cfg.update({k: v for k, v in on_disk.items() if k in DEFAULT_CONFIG})
    except FileNotFoundError:
        pass
    except (json.JSONDecodeError, OSError) as e:
        log.error("config.json unreadable, using defaults: %s", e)
    # The "planner" screen (it followed the export's view) is gone: its old
    # choice becomes the daily screen, what it drew without a bingo view.
    if cfg["screen"] == "planner":
        cfg["screen"] = "daily"
    if cfg["screen"] not in screens.SCREENS:
        log.warning("configured screen %r no longer exists, falling back", cfg["screen"])
        cfg["screen"] = screens.DEFAULT_SCREEN
    if cfg["rotation"] not in ROTATIONS:
        cfg["rotation"] = 0
    if not isinstance(cfg.get("image_rotations"), dict):
        cfg["image_rotations"] = {}
    cfg["image_placements"] = _clean_placements(cfg.get("image_placements"))
    if not isinstance(cfg.get("reviewed_images"), list):
        cfg["reviewed_images"] = []
    if cfg["portrait_layout"] not in screens.PORTRAIT_LAYOUTS:
        cfg["portrait_layout"] = screens.DEFAULT_PORTRAIT_LAYOUT
    if cfg["line_pictures"] not in LINE_PICTURES:
        log.warning("line_pictures %r is unknown, falling back to %s",
                    cfg["line_pictures"], LINE_PICTURES[0])
        cfg["line_pictures"] = LINE_PICTURES[0]
    try:
        _bingo_card(cfg["bingo_card"])
    except ValueError:
        log.warning("bingo_card is not a card id, falling back to the example card")
        cfg["bingo_card"] = None
    try:
        cfg["refresh_anchor"] = parse_anchor(cfg["refresh_anchor"])
    except ValueError:
        log.warning("refresh_anchor %r is not HH:MM, falling back", cfg["refresh_anchor"])
        cfg["refresh_anchor"] = config.DEFAULT_REFRESH_ANCHOR
    return cfg


def _clean_placements(v) -> dict:
    """image_placements as read from disk, with any malformed entry (not a
    {file: {layout: placement}} mapping, or a placement that doesn't
    validate) dropped and logged."""
    if not isinstance(v, dict):
        if v is not None:
            log.warning("image_placements is not a mapping, dropping it")
        return {}
    out = {}
    for f, per in v.items():
        if not isinstance(per, dict):
            log.warning("dropping malformed placements for %s", f)
            continue
        kept = {}
        for lay, p in per.items():
            try:
                q = screens.normalize_placement(p)
            except ValueError as e:
                log.warning("dropping placement for %s in %s: %s", f, lay, e)
                continue
            if q:
                kept[lay] = q
        if kept:
            out[f] = kept
    return out


def _bingo_card(v) -> str | None:
    """A card id, or None for no card. Whether the export has that card is
    the render's question, not the config's: cards come and go."""
    if v is not None and not planner_source.is_card_id(v):
        raise ValueError("bingo_card must be a card id (1-64 letters, digits, _ or -) or null")
    return v


def parse_anchor(v) -> str:
    """Validate a local "HH:MM" time; returns it zero-padded."""
    try:
        hh, mm = (int(p) for p in str(v).split(":"))
    except ValueError:
        raise ValueError("refresh_anchor must be HH:MM") from None
    if not (0 <= hh < 24 and 0 <= mm < 60):
        raise ValueError("refresh_anchor must be HH:MM")
    return f"{hh:02d}:{mm:02d}"


def save_config(cfg: dict) -> None:
    with _lock:
        _atomic_write(_config_path(), json.dumps(cfg, indent=2))


def update_config(**changes) -> dict:
    """Validated read-modify-write. Returns the new config."""
    with _lock:
        return _apply(load_config(), changes)


def mutate(fn) -> dict:
    """update_config where the changes depend on the current config; fn runs under the lock."""
    with _lock:
        cfg = load_config()
        return _apply(cfg, fn(cfg))


def _apply(cfg: dict, changes: dict) -> dict:
    if "refresh_minutes" in changes:
        v = int(changes["refresh_minutes"])
        cfg["refresh_minutes"] = max(config.MIN_REFRESH_MINUTES, min(config.MAX_REFRESH_MINUTES, v))
    if "refresh_anchor" in changes:
        cfg["refresh_anchor"] = parse_anchor(changes["refresh_anchor"])
    if "screen" in changes:
        if changes["screen"] not in screens.SCREENS:
            raise ValueError(f"unknown screen: {changes['screen']}")
        cfg["screen"] = changes["screen"]
    if "bingo_card" in changes:
        cfg["bingo_card"] = _bingo_card(changes["bingo_card"])
    if "rotation" in changes:
        v = int(changes["rotation"])
        if v not in ROTATIONS:
            raise ValueError("rotation must be 0, 90, 180 or 270")
        cfg["rotation"] = v
    if "portrait_layout" in changes:
        if changes["portrait_layout"] not in screens.PORTRAIT_LAYOUTS:
            raise ValueError(f"unknown portrait layout: {changes['portrait_layout']}")
        cfg["portrait_layout"] = changes["portrait_layout"]
    if "line_pictures" in changes:
        if changes["line_pictures"] not in LINE_PICTURES:
            raise ValueError(f"line_pictures must be one of {', '.join(LINE_PICTURES)}")
        cfg["line_pictures"] = changes["line_pictures"]
    if "tethered" in changes:
        cfg["tethered"] = bool(changes["tethered"])
    if "tethered_poll_seconds" in changes:
        cfg["tethered_poll_seconds"] = max(5, min(600, int(changes["tethered_poll_seconds"])))
    if "latitude" in changes:
        v = float(changes["latitude"])
        if not -90 <= v <= 90:
            raise ValueError("latitude out of range")
        cfg["latitude"] = v
    if "longitude" in changes:
        v = float(changes["longitude"])
        if not -180 <= v <= 180:
            raise ValueError("longitude out of range")
        cfg["longitude"] = v
    if "location_name" in changes:
        cfg["location_name"] = str(changes["location_name"])[:60]
    if "snow_latitude" in changes:
        v = float(changes["snow_latitude"])
        if not -90 <= v <= 90:
            raise ValueError("snow latitude out of range")
        cfg["snow_latitude"] = v
    if "snow_longitude" in changes:
        v = float(changes["snow_longitude"])
        if not -180 <= v <= 180:
            raise ValueError("snow longitude out of range")
        cfg["snow_longitude"] = v
    if "snow_location_name" in changes:
        cfg["snow_location_name"] = str(changes["snow_location_name"])[:60]
    if "show_snow" in changes:
        cfg["show_snow"] = bool(changes["show_snow"])

    if "animal_offset" in changes:
        cfg["animal_offset"] = int(changes["animal_offset"])
    if "animal_period_days" in changes:
        cfg["animal_period_days"] = max(1, min(365, int(changes["animal_period_days"])))
    if "vetoed_images" in changes:
        v = changes["vetoed_images"]
        if not isinstance(v, list):
            raise TypeError("vetoed_images must be a list")
        cfg["vetoed_images"] = sorted({str(n) for n in v})
    if "image_rotations" in changes:
        v = changes["image_rotations"]
        if not isinstance(v, dict):
            raise TypeError("image_rotations must be a mapping")
        rots = {}
        for k, deg in v.items():
            deg = int(deg) % 360
            if deg not in ROTATIONS:
                raise ValueError("image rotation must be 0, 90, 180 or 270")
            if deg:
                rots[str(k)] = deg
        cfg["image_rotations"] = rots
    if "image_placements" in changes:
        v = changes["image_placements"]
        if not isinstance(v, dict):
            raise TypeError("image_placements must be a mapping")
        places = {}
        for f, per in v.items():
            if not isinstance(per, dict):
                raise TypeError("image_placements values must map art layouts to placements")
            per = {str(lay): q for lay, p in per.items()
                   if (q := screens.normalize_placement(p))}
            if per:
                places[str(f)] = per
        cfg["image_placements"] = places
    if "reviewed_images" in changes:
        v = changes["reviewed_images"]
        if not isinstance(v, list):
            raise TypeError("reviewed_images must be a list")
        cfg["reviewed_images"] = sorted({str(n) for n in v})
    save_config(cfg)
    return cfg


def bump_version() -> dict:
    with _lock:
        cfg = load_config()
        cfg["image_version"] += 1
        save_config(cfg)
        return cfg


# ── ndjson logs ───────────────────────────────────────────────────────────────

def _append_ndjson(path: Path, record: dict, cap: int) -> None:
    record = {"ts": time.time(), **record}
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as f:
            f.write(json.dumps(record) + "\n")
        try:
            lines = path.read_text().splitlines()
            if len(lines) > cap:
                _atomic_write(path, "\n".join(lines[-cap // 2:]) + "\n")
        except OSError as e:
            log.warning("ndjson cap check failed for %s: %s", path, e)


def _read_ndjson(path: Path, limit: int) -> list[dict]:
    try:
        lines = path.read_text().splitlines()
    except FileNotFoundError:
        return []
    out = []
    for line in lines[-limit:]:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    out.reverse()  # newest first
    return out


PROBLEM_EVENT_KINDS = {"error", "device_error"}


def log_event(kind: str, message: str, **extra) -> None:
    """Server-side event trail (renders, config changes, device errors) —
    served at /api/events so debugging doesn't require shell access.
    Problem kinds aren't echoed to the log: their callers log them at
    WARNING/ERROR with the detail, and an INFO echo would put a failure in
    app.log under the wrong level."""
    if kind not in PROBLEM_EVENT_KINDS:
        log.info("event %s: %s", kind, message)
    _append_ndjson(config.DATA_DIR / "events.ndjson", {"kind": kind, "message": message, **extra},
                   config.MAX_EVENT_LINES)


def read_events(limit: int = 100) -> list[dict]:
    return _read_ndjson(config.DATA_DIR / "events.ndjson", limit)


def log_checkin(payload: dict) -> None:
    _append_ndjson(config.DATA_DIR / "checkins.ndjson", payload, config.MAX_CHECKIN_LINES)


def read_checkins(limit: int = 50) -> list[dict]:
    return _read_ndjson(config.DATA_DIR / "checkins.ndjson", limit)


# ── battery ───────────────────────────────────────────────────────────────────

# Resting voltage → charge for a single-cell Li-ion/LiPo under the light load
# of a waking ESP32. Approximate (cells and temperature vary); good enough for
# a "should I charge it this week" glance. Linear between points.
_LIION_CURVE = [(3.30, 0), (3.50, 10), (3.60, 20), (3.65, 30), (3.70, 40),
                (3.75, 50), (3.80, 60), (3.90, 70), (4.00, 80), (4.10, 90),
                (4.20, 100)]


def battery_percent(volts) -> int | None:
    """Voltage → 0–100 %, or None for a missing/implausible reading."""
    try:
        v = float(volts)
    except (TypeError, ValueError):
        return None
    if not 2.5 <= v <= 5.0:
        return None
    pts = _LIION_CURVE
    if v <= pts[0][0]:
        return 0
    if v >= pts[-1][0]:
        return 100
    for (v0, p0), (v1, p1) in zip(pts, pts[1:]):
        if v0 <= v <= v1:
            return round(p0 + (p1 - p0) * (v - v0) / (v1 - v0))
    return None
