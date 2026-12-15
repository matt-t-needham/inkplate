"""All tunables and env vars for inkplate-dash.

Follows the bix-ai convention: one module owns every knob, everything else
imports from here. Values are read at import time except paths used by tests,
which are read via functions so tests can monkeypatch DATA_DIR.
"""

import os
from pathlib import Path

# ── Paths ─────────────────────────────────────────────────────────────────────
# DATA_DIR holds mutable state: config.json, rendered images, ndjson logs.
# In Docker this is a bind mount of inkplate_dash/data so it survives rebuilds.
DATA_DIR = Path(os.environ.get("INKPLATE_DATA_DIR", "data"))
LOG_DIR = Path(os.environ.get("INKPLATE_LOG_DIR", "logs"))

# ── Display hardware ──────────────────────────────────────────────────────────
# Inkplate 13SPECTRA panel: 13" E-Ink Spectra 6, landscape.
DISPLAY_WIDTH = int(os.environ.get("INKPLATE_WIDTH", "1600"))
DISPLAY_HEIGHT = int(os.environ.get("INKPLATE_HEIGHT", "1200"))

# ── Refresh cadence defaults (overridable live via the control pane) ──────────
DEFAULT_REFRESH_MINUTES = int(os.environ.get("INKPLATE_REFRESH_MINUTES", "60"))
# Bounds the control pane enforces. A Spectra full refresh takes ~20s and
# costs battery — sub-minute cadences make no sense on this hardware.
MIN_REFRESH_MINUTES = 1
MAX_REFRESH_MINUTES = 24 * 60

# Wake slots run every refresh_minutes from this local time (container TZ)
# and restart at it each day, so it always gets a refresh even when the
# cadence doesn't divide 24h — the morning frame (new animal, today's
# forecast) lands at this time.
DEFAULT_REFRESH_ANCHOR = os.environ.get("INKPLATE_REFRESH_ANCHOR", "06:00")
# The device's RTC drifts, so a wake this close before a slot counts as that
# slot: it renders the slot's frame and sleeps to the one after, instead of
# waking again minutes later.
WAKE_GRACE_S = 600

# Tethered mode: device skips deep sleep and polls fast (bring-up/debugging).
DEFAULT_TETHERED_POLL_SECONDS = int(os.environ.get("INKPLATE_TETHERED_POLL_SECONDS", "15"))

# ── Dashboard data sources ────────────────────────────────────────────────────
# Default location: seeded from the HTPC's IP geolocation at scaffold time
# (Portland, OR); editable live in the control pane.
# Defaults are central Portland; set INKPLATE_LAT/LON for your actual spot
# (the deployment passes them from bix-infra/.env, which is not committed).
DEFAULT_LATITUDE = float(os.environ.get("INKPLATE_LAT", "45.5152"))
DEFAULT_LONGITUDE = float(os.environ.get("INKPLATE_LON", "-122.6784"))
DEFAULT_LOCATION_NAME = os.environ.get("INKPLATE_LOCATION", "Portland, OR")

# Snow report location (seasonal; toggled in the pane). Mt Hood Meadows base.
DEFAULT_SNOW_LATITUDE = float(os.environ.get("INKPLATE_SNOW_LAT", "45.3317"))
DEFAULT_SNOW_LONGITUDE = float(os.environ.get("INKPLATE_SNOW_LON", "-121.6649"))
DEFAULT_SNOW_LOCATION_NAME = os.environ.get("INKPLATE_SNOW_LOCATION", "Mt. Hood Meadows")
SNOW_TTL_S = int(os.environ.get("INKPLATE_SNOW_TTL_S", "3600"))
WEATHER_TTL_S = int(os.environ.get("INKPLATE_WEATHER_TTL_S", "1800"))
# The week's forecast on the daily screen. Long on purpose: each time a high
# moves by a degree the panel redraws, so it may move at most this often.
FORECAST_TTL_S = int(os.environ.get("INKPLATE_FORECAST_TTL_S", str(6 * 3600)))
# Contact for the User-Agent sent to public APIs (Wikimedia asks for one).
CONTACT = os.environ.get("INKPLATE_CONTACT", "https://github.com/matt-t-needham/inkplate")

# Width of the Commons thumbnail we request for the daily animal print.
ANIMAL_IMG_WIDTH = int(os.environ.get("INKPLATE_ANIMAL_IMG_WIDTH", "1000"))

# ── Planner ───────────────────────────────────────────────────────────────────
# The planner service's export (inkplate.json; planner_source.SCHEMA_VERSION).
# Unset: the planner screens draw planner_stub's example data.
PLANNER_EXPORT = (Path(os.environ["INKPLATE_PLANNER_EXPORT"])
                  if os.environ.get("INKPLATE_PLANNER_EXPORT") else None)
# The planner rewrites the export hourly; older than this and the planner
# screens say it is offline (twice the cadence, so one missed write is fine).
PLANNER_STALE_S = 2 * 3600
# The planner fetches the calendar feeds itself; when its oldest feed was
# last fetched this long ago, or never, the daily screen says the calendar
# is offline (DECISIONS §37).
CALENDAR_STALE_S = 6 * 3600

# ── Daily photo (Immich, DECISIONS §32) ───────────────────────────────────────
# The portrait daily screen hangs one photo a day from the household's Immich
# under the animal print. The key is read-only (asset.read and search); with
# it unset the photo slot is off. Secrets come from bix-infra/.env.
IMMICH_URL = os.environ.get("IMMICH_URL", "http://immich-server:2283/api").rstrip("/")
IMMICH_FRAME_API_KEY = os.environ.get("IMMICH_FRAME_API_KEY", "")
# The first photo (the one that hangs alone) is recent: taken in the last
# this many days. The second (two-photos mode) is older: taken between these
# many calendar months ago (newest, oldest). An empty window falls back to
# wider ones (DECISIONS §40).
PHOTO_RECENT_DAYS = 14
PHOTO_OLDER_MONTHS = (2, 18)
# After a failed pick, the next render waits this long before asking again
# (the last good pick, or no photo, is shown meanwhile).
PHOTO_RETRY_S = 3600
# Cached previews kept in DATA_DIR/cache/photo/, newest first.
PHOTO_KEEP = 3

# ── Retention ─────────────────────────────────────────────────────────────────
# ndjson logs are capped by line count on write (cheap, no cron needed).
MAX_CHECKIN_LINES = int(os.environ.get("INKPLATE_MAX_CHECKINS", "5000"))
MAX_EVENT_LINES = int(os.environ.get("INKPLATE_MAX_EVENTS", "5000"))

# ── Fonts ─────────────────────────────────────────────────────────────────────
# DejaVu ships in the Docker image (fonts-dejavu-core/-extra) and on the host.
# Michroma (the rage channel's display font) is vendored in ./fonts.
_APP_DIR = Path(__file__).resolve().parent

FONT_PATHS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
]
FONT_BOLD_PATHS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
]
FONT_DISPLAY_PATHS = [
    str(_APP_DIR / "fonts" / "Michroma-Regular.ttf"),
]
# Weather Icons by Erik Flowers (SIL OFL 1.1) — erikflowers.github.io/weather-icons
FONT_WEATHER_PATHS = [
    str(_APP_DIR / "fonts" / "weathericons-regular-webfont.ttf"),
]
# Caveat (SIL OFL 1.1), a variable font with a weight axis: the photo
# polaroid's handwriting (DECISIONS §32).
FONT_HAND_PATH = str(_APP_DIR / "fonts" / "Caveat-Variable.ttf")
# Noto Emoji (SIL OFL 1.1), outline emoji for text people typed (emoji_text).
FONT_EMOJI_PATH = str(_APP_DIR / "fonts" / "NotoEmoji-Variable.ttf")
FONT_SERIF_ITALIC_PATHS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Italic.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSerif-Italic.ttf",  # host dev fallback
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]
