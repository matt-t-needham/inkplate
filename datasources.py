"""External data for the dashboard screen, with disk-backed caching.

Every fetcher follows the same contract:
- called synchronously from the render thread (renders already run off the
  event loop via asyncio.to_thread);
- caches to DATA_DIR/cache/ with a TTL, so renders are fast and upstream APIs
  are hit gently;
- on fetch failure, serves the last good cached value (stale-is-better-than-
  blank for a wall display); a one-off blip is only noted at INFO, and the
  failure is logged as a warning + pane event once it repeats
  (REPEATED_FAILURES in a row) or when there is no cached value to serve;
- returns None only when there has never been a successful fetch.

Tests monkeypatch `_get_json` / `_get_bytes` — nothing here should be hit by
the offline suite or the Docker build's test stage.
"""

import json
import logging
import os
import re
import threading
import time
from datetime import date, timedelta
from pathlib import Path

import httpx

import config

log = logging.getLogger("inkplate.datasources")


def _log_event(message: str) -> None:
    # Lazy import: state imports screens, screens imports this module — a
    # top-level `import state` here closes that loop and breaks startup.
    import state
    state.log_event("error", message)

_UA = f"inkplate-dash/0.1 (personal e-paper dashboard; {config.CONTACT})"


def _get_json(url: str, params: dict | None = None, timeout: float = 15.0):
    with httpx.Client(timeout=timeout, headers={"User-Agent": _UA}, follow_redirects=True) as c:
        r = c.get(url, params=params)
        r.raise_for_status()
        return r.json()


def _get_bytes(url: str, timeout: float = 30.0) -> bytes:
    with httpx.Client(timeout=timeout, headers={"User-Agent": _UA}, follow_redirects=True) as c:
        r = c.get(url)
        r.raise_for_status()
        return r.content


def slot_for(day: date, period_days: int = 1, offset: int = 0) -> int:
    """The content slot for a date: an integer that advances once every
    `period_days`, plus the pane's manual cycle `offset`."""
    return day.toordinal() // max(1, int(period_days)) + offset


# ── cache helpers ─────────────────────────────────────────────────────────────

def _cache_dir() -> Path:
    d = config.DATA_DIR / "cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _cache_read(name: str) -> dict | None:
    try:
        return json.loads((_cache_dir() / name).read_text())
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return None


def _cache_write(name: str, payload: dict) -> None:
    p = _cache_dir() / name
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload))
    os.replace(tmp, p)


# Consecutive failed fetches of one source before it is reported. Upstreams
# blip (Open-Meteo 503'd once on 2026-10-15 and was fine on the next try), and
# the stale copy covers a blip, so only a run of failures is worth a warning.
REPEATED_FAILURES = 3


def _cached_fetch(name: str, ttl_s: float, fetch, on_error_event: str):
    """Generic TTL cache with stale-on-error. `fetch` returns the data dict.
    The run of consecutive failures is kept in the cache entry, so it survives
    restarts; see REPEATED_FAILURES."""
    cached = _cache_read(name)
    if cached and (time.time() - cached.get("fetched_at", 0)) < ttl_s:
        return cached["data"]
    try:
        data = fetch()
    except Exception as e:
        failures = (cached.get("failures", 0) if cached else 0) + 1
        if cached is None or failures >= REPEATED_FAILURES:
            run = f" ({failures} in a row)" if failures > 1 else ""
            log.warning("%s fetch failed%s: %s", on_error_event, run, e)
            _log_event(f"{on_error_event} fetch failed{run}: {e}")
        else:
            # A one-off: the cached copy is still on the panel. Worded so the
            # nightly log review doesn't flag it; the warning above fires if
            # it keeps happening.
            log.info("%s upstream unavailable (%s), serving the cached copy; "
                     "%d in a row, reported at %d", on_error_event, type(e).__name__,
                     failures, REPEATED_FAILURES)
        if cached is None:
            return None
        _cache_write(name, {**cached, "failures": failures})
        return cached["data"]
    if cached and cached.get("failures", 0) >= REPEATED_FAILURES:
        log.info("%s fetch recovered after %d in a row", on_error_event, cached["failures"])
        _log_event(f"{on_error_event} fetch recovered after {cached['failures']} in a row")
    _cache_write(name, {"fetched_at": time.time(), "data": data})
    return data


# ── weather (Open-Meteo, keyless) ─────────────────────────────────────────────

WMO_KINDS = {
    # Open-Meteo WMO 4677 weather code → icon kind (keys of screens.WI_GLYPHS).
    # NB this is the 4677 table, *not* the 4680 one the Weather Icons font
    # ships classes for — the numbers overlap but the meanings differ, so the
    # mapping is written out rather than borrowed.
    0: "sun", 1: "sun",                                  # clear / mainly clear
    2: "partly", 3: "cloud",                             # partly / overcast
    45: "fog", 48: "fog",                                # fog, rime fog
    51: "drizzle", 53: "drizzle", 55: "drizzle",         # drizzle
    56: "sleet", 57: "sleet",                            # freezing drizzle
    61: "rain", 63: "rain", 65: "rain",                  # rain
    66: "sleet", 67: "sleet",                            # freezing rain
    71: "snow", 73: "snow", 75: "snow", 77: "snow",      # snow / grains
    80: "showers", 81: "showers", 82: "showers",         # rain showers
    85: "snow", 86: "snow",                              # snow showers
    95: "storm",                                         # thunderstorm
    96: "hail", 99: "hail",                              # thunderstorm w/ hail
}


def icon_kind(wmo_code) -> str:
    try:
        return WMO_KINDS.get(int(wmo_code), "cloud")
    except (TypeError, ValueError):
        return "cloud"


def get_weather(latitude: float, longitude: float) -> dict | None:
    """Current temp + 3 daily entries (today first). Cached 30 min."""
    def fetch():
        raw = _get_json(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": latitude, "longitude": longitude,
                "current": "temperature_2m,weather_code",
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,sunrise,sunset",
                "timezone": "auto", "forecast_days": 3,
            },
        )
        daily = raw["daily"]
        days = []
        for i in range(len(daily["time"])):
            days.append({
                "date": daily["time"][i],
                "code": daily["weather_code"][i],
                "tmax": daily["temperature_2m_max"][i],
                "tmin": daily["temperature_2m_min"][i],
                "sunrise": daily["sunrise"][i],
                "sunset": daily["sunset"][i],
            })
        return {
            "current_c": raw["current"]["temperature_2m"],
            "current_code": raw["current"]["weather_code"],
            "days": days,
        }

    # Coordinates are part of the cache key so a location change in the pane
    # takes effect at the next render, not after the old TTL expires.
    return _cached_fetch(f"weather_{latitude:.3f}_{longitude:.3f}.json",
                         config.WEATHER_TTL_S, fetch, "weather")


def get_forecast(latitude: float, longitude: float) -> dict | None:
    """{ISO date: {"code", "tmax"}} from today on, a week and a day so a copy
    cached before midnight still covers the next day's week. Apart from
    get_weather for its longer cache (config.FORECAST_TTL_S). A day the API
    has no figures for is left out."""
    def fetch():
        daily = _get_json(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": latitude, "longitude": longitude,
                "daily": "weather_code,temperature_2m_max",
                "timezone": "auto", "forecast_days": 8,
            },
        )["daily"]
        return {day: {"code": code, "tmax": tmax}
                for day, code, tmax in zip(daily["time"], daily["weather_code"],
                                           daily["temperature_2m_max"])
                if code is not None and tmax is not None}

    return _cached_fetch(f"forecast_{latitude:.3f}_{longitude:.3f}.json",
                         config.FORECAST_TTL_S, fetch, "forecast")


# ── snow report (Open-Meteo, seasonal) ────────────────────────────────────────

def get_snow(latitude: float, longitude: float) -> dict | None:
    """Snowpack and snowfall at a ski area: modelled depth now, snowfall over
    the last 72 h, and per-day snowfall + weather code for today and the next
    two days. Open-Meteo models a grid cell, so depth is an estimate, not the
    resort's reported base. Cached 1 h; stale-on-error like the weather."""
    from datetime import datetime, timedelta

    def fetch():
        raw = _get_json(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": latitude, "longitude": longitude,
                "current": "snow_depth",
                "hourly": "snowfall",
                "daily": "snowfall_sum,weather_code",
                "timezone": "auto", "past_days": 3, "forecast_days": 3,
            },
        )
        now = datetime.fromisoformat(raw["current"]["time"])
        cutoff = now - timedelta(hours=72)
        hourly = raw["hourly"]
        recent = sum(v or 0 for t, v in zip(hourly["time"], hourly["snowfall"])
                     if cutoff < datetime.fromisoformat(t) <= now)
        daily = raw["daily"]
        today = now.date().isoformat()
        days = [{"date": t, "snow_cm": daily["snowfall_sum"][i] or 0,
                 "code": daily["weather_code"][i]}
                for i, t in enumerate(daily["time"]) if t >= today][:3]
        return {
            "depth_cm": (raw["current"]["snow_depth"] or 0) * 100,  # API gives metres
            "recent_cm": recent,
            "days": days,
        }

    return _cached_fetch(f"snow_{latitude:.3f}_{longitude:.3f}.json",
                         config.SNOW_TTL_S, fetch, "snow")


# ── daily animal print (Wikimedia Commons, several historical corpuses) ──────
# Each day picks an animal and a starting collection (both deterministic),
# then falls through the eligible collections until one has a usable plate.
# Latin genus terms where filenames are binomials; common names for the
# English-titled corpuses.

# (common name, Latin search term, native range, kind)
ANIMALS = [
    ("fox", "Vulpes", "the Northern Hemisphere", "mammal"),
    ("owl", "Strix", "Eurasia", "bird"),
    ("bear", "Ursus", "the Northern Hemisphere", "mammal"),
    ("hare", "Lepus", "the Northern Hemisphere", "mammal"),
    ("wolf", "Canis lupus", "Eurasia & North America", "mammal"),
    ("lion", "Felis leo", "Africa & India", "mammal"),
    ("tiger", "Panthera tigris", "Asia", "mammal"),
    ("elephant", "Elephas", "South Asia", "mammal"),
    ("rhinoceros", "Rhinoceros", "South Asia", "mammal"),
    ("hippopotamus", "Hippopotamus", "sub-Saharan Africa", "mammal"),
    ("giraffe", "Giraffa", "Africa", "mammal"),
    ("camel", "Camelus", "Central Asia & Arabia", "mammal"),
    ("zebra", "Equus zebra", "southern Africa", "mammal"),
    ("otter", "Lutra", "Eurasia", "mammal"),
    ("badger", "Meles", "Eurasia", "mammal"),
    ("hedgehog", "Erinaceus", "Europe", "mammal"),
    ("squirrel", "Sciurus", "Eurasia & the Americas", "mammal"),
    ("beaver", "Castor", "Eurasia & North America", "mammal"),
    ("porcupine", "Hystrix", "Africa & Asia", "mammal"),
    ("kangaroo", "Macropus", "Australia", "mammal"),
    ("sloth", "Bradypus", "Central & South America", "mammal"),
    ("armadillo", "Dasypus", "the Americas", "mammal"),
    ("pangolin", "Manis", "Asia", "mammal"),
    ("bat", "Vespertilio", "Eurasia", "mammal"),
    ("manatee", "Trichechus", "the Caribbean & Amazon", "mammal"),
    ("seal", "Phoca", "northern seas", "mammal"),
    ("paper nautilus", "Argonauta", "warm seas worldwide", "invert"),
    ("man o' war", "Physalia", "warm oceans", "invert"),
    ("walrus", "Odobenus", "the Arctic", "mammal"),
    ("orangutan", "Pongo", "Borneo & Sumatra", "mammal"),
    ("lemur", "Lemur", "Madagascar", "mammal"),
    ("tapir", "Tapirus", "South America & Asia", "mammal"),
    ("anteater", "Myrmecophaga", "Central & South America", "mammal"),
    ("opossum", "Didelphis", "the Americas", "mammal"),
    ("platypus", "Ornithorhynchus", "Australia", "mammal"),
    ("wombat", "Vombatus", "Australia", "mammal"),
    ("eagle", "Aquila", "the Northern Hemisphere", "bird"),
    ("falcon", "Falco", "every continent but Antarctica", "bird"),
    ("raven", "Corvus", "the Northern Hemisphere", "bird"),
    ("heron", "Ardea", "wetlands worldwide", "bird"),
    ("stork", "Ciconia", "Eurasia & Africa", "bird"),
    ("pelican", "Pelecanus", "warm coasts worldwide", "bird"),
    ("flamingo", "Phoenicopterus", "Africa & the Americas", "bird"),
    ("peacock", "Pavo", "South Asia", "bird"),
    ("parrot", "Psittacus", "West & Central Africa", "bird"),
    ("macaw", "Ara", "South America", "bird"),
    ("cockatoo", "Cacatua", "Australia & New Guinea", "bird"),
    ("toucan", "Ramphastos", "Central & South America", "bird"),
    ("hummingbird", "Trochilus", "the Americas", "bird"),
    ("butterflyfish", "Chaetodon", "tropical reefs", "fish"),
    ("cock-of-the-rock", "Rupicola", "the Amazon", "bird"),
    ("hoatzin", "Opisthocomus", "the Amazon", "bird"),
    ("harpy eagle", "Harpyia", "South America", "bird"),
    ("ibis", "Eudocimus", "the Americas", "bird"),
    ("condor", "Vultur", "the Andes", "bird"),
    ("bird-of-paradise", "Paradisea apoda", "New Guinea", "bird"),
    ("hornbill", "Buceros", "Southeast Asia", "bird"),
    ("cassowary", "Casuarius", "New Guinea & Australia", "bird"),
    ("lyrebird", "Menura", "Australia", "bird"),
    ("albatross", "Diomedea", "the Southern Ocean", "bird"),
    ("penguin", "Aptenodytes", "Antarctica", "bird"),
    ("ostrich", "Struthio", "Africa", "bird"),
    ("swan", "Cygnus", "the Northern Hemisphere", "bird"),
    ("kingfisher", "Alcedo", "Eurasia & North Africa", "bird"),
    ("woodpecker", "Picus", "Eurasia", "bird"),
    ("crocodile", "Crocodilus", "Africa & Asia", "reptile"),
    ("tortoise", "Testudo", "the Mediterranean", "reptile"),
    ("chameleon", "Chamaeleo", "Africa & Madagascar", "reptile"),
    ("python", "Python", "Africa & Asia", "reptile"),
    ("frog", "Rana", "the Northern Hemisphere", "amphibian"),
    ("salamander", "Salamandra", "Europe", "amphibian"),
    ("shark", "Carcharias", "oceans worldwide", "fish"),
    ("ray", "Raja", "the Atlantic", "fish"),
    ("seahorse", "Hippocampus", "coastal seas worldwide", "fish"),
    ("octopus", "Octopus", "oceans worldwide", "invert"),
    ("nautilus", "Nautilus", "the Indo-Pacific", "invert"),
    ("lobster", "Homarus", "the North Atlantic", "invert"),
    ("crab", "Cancer", "coastal seas", "invert"),
    ("beetle", "Scarabaeus", "Africa & the Mediterranean", "invert"),
    ("butterfly", "Papilio", "every continent but Antarctica", "invert"),
    ("dragonfly", "Libellula", "the Northern Hemisphere", "invert"),
    ("mantis", "Mantis", "warm regions worldwide", "invert"),
    # ── the ocean ─────────────────────────────────────────────────────────────
    ("john dory", "Zeus faber", "the Atlantic & Mediterranean", "fish"),
    ("triggerfish", "Balistes", "tropical reefs", "fish"),
    ("sea lion", "Otaria", "Pacific coasts", "mammal"),
    ("sea cucumber", "Holothuria", "sea floors worldwide", "invert"),
    ("dugong", "Dugong", "the Indian Ocean", "mammal"),
    ("sea turtle", "Chelonia", "tropical seas", "reptile"),
    ("swordfish", "Xiphias", "open oceans", "fish"),
    ("tuna", "Thynnus", "open oceans", "fish"),
    ("sunfish", "Orthagoriscus", "open oceans", "fish"),
    ("flying fish", "Exocoetus", "warm seas", "fish"),
    ("anglerfish", "Lophius", "the Atlantic", "fish"),
    ("pufferfish", "Diodon", "tropical seas", "fish"),
    ("sawfish", "Pristis", "warm coasts", "fish"),
    ("torpedo ray", "Torpedo", "the Mediterranean & Atlantic", "fish"),
    ("sturgeon", "Acipenser", "rivers of the Northern Hemisphere", "fish"),
    ("salmon", "Salmo", "the North Atlantic & its rivers", "fish"),
    ("pike", "Esox", "northern lakes & rivers", "fish"),
    ("carp", "Cyprinus", "Eurasia", "fish"),
    ("cod", "Gadus", "the North Atlantic", "fish"),
    ("herring", "Clupea", "the North Atlantic", "fish"),
    ("eel", "Anguilla", "Atlantic rivers & the Sargasso", "fish"),
    ("moray eel", "Muraena", "warm seas", "fish"),
    ("remora", "Echeneis", "warm seas", "fish"),
    ("squid", "Loligo", "oceans worldwide", "invert"),
    ("cuttlefish", "Sepia", "the Mediterranean & Atlantic", "invert"),
    ("jellyfish", "Medusa", "oceans worldwide", "invert"),
    ("starfish", "Asterias", "coastal seas", "invert"),
    ("sea urchin", "Echinus", "coastal seas", "invert"),
    ("sea anemone", "Actinia", "coastal rocks worldwide", "invert"),
    ("coral", "Madrepora", "tropical reefs", "invert"),
    ("barnacle", "Lepas", "oceans worldwide", "invert"),
    ("hermit crab", "Pagurus", "coastal seas", "invert"),
    ("shrimp", "Palaemon", "coastal seas", "invert"),
    ("horseshoe crab", "Limulus", "Atlantic coasts", "invert"),
    ("crayfish", "Astacus", "rivers & coasts", "invert"),
    ("pipefish", "Syngnathus", "coastal shallows", "fish"),
    ("lamprey", "Petromyzon", "northern rivers & coasts", "fish"),
    ("ratfish", "Chimaera", "deep northern seas", "fish"),
    ("wrasse", "Labrus", "the Atlantic & Mediterranean", "fish"),
    ("moon jelly", "Aurelia", "coastal seas worldwide", "invert"),
    ("by-the-wind sailor", "Velella", "open oceans", "invert"),
    ("sea slug", "Doris", "coastal seas worldwide", "invert"),
    ("feather star", "Comatula", "tropical reefs", "invert"),
    ("murex snail", "Murex", "the Mediterranean", "invert"),
    ("oyster", "Ostrea", "coastal seas worldwide", "invert"),
    ("scallop", "Pecten", "coastal seas worldwide", "invert"),
    ("sea worm", "Nereis", "sea floors worldwide", "invert"),
    # ── more beasts of the land ───────────────────────────────────────────────
    ("leopard", "Felis pardus", "Africa & Asia", "mammal"),
    ("lynx", "Felis lynx", "northern forests", "mammal"),
    ("hyena", "Hyaena", "Africa & Asia", "mammal"),
    ("jackal", "Canis aureus", "Africa & Asia", "mammal"),
    ("wild boar", "Sus scrofa", "Eurasia", "mammal"),
    ("red deer", "Cervus elaphus", "Eurasia", "mammal"),
    ("moose", "Cervus alces", "northern forests", "mammal"),
    ("reindeer", "Rangifer", "the Arctic", "mammal"),
    ("ibex", "Capra ibex", "the Alps", "mammal"),
    ("chamois", "Antilope rupicapra", "European mountains", "mammal"),
    ("antelope", "Antilope", "Africa & Asia", "mammal"),
    ("gazelle", "Antilope gazella", "Africa & Arabia", "mammal"),
    ("bison", "Bison", "North America & Europe", "mammal"),
    ("buffalo", "Bos bubalis", "South Asia", "mammal"),
    ("mole", "Talpa", "Europe", "mammal"),
    ("weasel", "Mustela", "the Northern Hemisphere", "mammal"),
    ("marten", "Martes", "northern forests", "mammal"),
    ("wolverine", "Gulo", "the far north", "mammal"),
    ("raccoon", "Procyon", "North America", "mammal"),
    ("skunk", "Mephitis", "the Americas", "mammal"),
    ("marmot", "Marmota", "mountain meadows", "mammal"),
    ("dormouse", "Myoxus", "Europe", "mammal"),
    ("jerboa", "Dipus", "Central Asian deserts", "mammal"),
    ("capybara", "Hydrochoerus", "South America", "mammal"),
    ("guinea pig", "Cavia", "the Andes", "mammal"),
    ("chinchilla", "Chinchilla", "the Andes", "mammal"),
    ("gorilla", "Gorilla", "Central Africa", "mammal"),
    ("gibbon", "Hylobates", "Southeast Asia", "mammal"),
    # Papio, not the period "Cynocephalus": that genus now names the colugo
    # (Cynocephalus volans), so the old term captioned a flying lemur as
    # a baboon. The colugo entry below keeps its own period name.
    ("baboon", "Papio", "Africa", "mammal"),
    ("aye-aye", "Cheiromys", "Madagascar", "mammal"),
    ("koala", "Phascolarctos", "Australia", "mammal"),
    ("thylacine", "Thylacinus", "Tasmania", "mammal"),
    ("bandicoot", "Perameles", "Australia", "mammal"),
    ("flying squirrel", "Pteromys", "northern forests", "mammal"),
    ("colugo", "Galeopithecus", "Southeast Asia", "mammal"),
    ("hyrax", "Hyrax", "Africa & Arabia", "mammal"),
    # ── more birds ────────────────────────────────────────────────────────────
    ("turkey", "Meleagris", "North America", "bird"),
    ("pheasant", "Phasianus", "Asia", "bird"),
    ("grouse", "Tetrao", "northern forests", "bird"),
    ("quail", "Coturnix", "Eurasia & Africa", "bird"),
    ("dove", "Columba", "worldwide", "bird"),
    ("cuckoo", "Cuculus", "Eurasia & Africa", "bird"),
    ("nightingale", "Luscinia", "Eurasia", "bird"),
    ("lark", "Alauda", "Eurasia & North Africa", "bird"),
    ("magpie", "Pica", "the Northern Hemisphere", "bird"),
    ("jay", "Garrulus", "Eurasia", "bird"),
    ("starling", "Sturnus", "Eurasia", "bird"),
    ("oriole", "Oriolus", "Eurasia & Africa", "bird"),
    ("bee-eater", "Merops", "Africa & Eurasia", "bird"),
    ("hoopoe", "Upupa", "Eurasia & Africa", "bird"),
    ("nightjar", "Caprimulgus", "worldwide", "bird"),
    ("crane", "Grus", "wetlands of Eurasia & America", "bird"),
    ("bustard", "Otis", "Eurasian steppes", "bird"),
    ("avocet", "Recurvirostra", "wetlands worldwide", "bird"),
    ("curlew", "Numenius", "coasts & moors", "bird"),
    ("lapwing", "Vanellus", "Eurasia", "bird"),
    ("puffin", "Fratercula", "the North Atlantic", "bird"),
    ("great auk", "Alca", "the North Atlantic", "bird"),
    ("gannet", "Sula", "Atlantic cliffs", "bird"),
    ("cormorant", "Phalacrocorax", "coasts worldwide", "bird"),
    ("frigatebird", "Fregata", "tropical oceans", "bird"),
    ("tropicbird", "Phaeton", "tropical oceans", "bird"),
    ("spoonbill", "Platalea", "wetlands of Eurasia & Africa", "bird"),
    ("kite", "Milvus", "Eurasia & Africa", "bird"),
    ("buzzard", "Buteo", "the Northern Hemisphere", "bird"),
    ("goshawk", "Astur", "northern forests", "bird"),
    ("emu", "Dromaius", "Australia", "bird"),
    ("kiwi", "Apteryx", "New Zealand", "bird"),
    ("dodo", "Didus", "Mauritius", "bird"),
    ("kookaburra", "Dacelo", "Australia", "bird"),
    ("sunbird", "Nectarinia", "Africa & Asia", "bird"),
    ("tanager", "Tanagra", "South America", "bird"),
    ("motmot", "Momotus", "Central & South America", "bird"),
    ("trogon", "Trogon", "tropical forests", "bird"),
    # ── more reptiles & amphibians ────────────────────────────────────────────
    ("iguana", "Iguana", "Central & South America", "reptile"),
    ("monitor lizard", "Varanus", "Africa, Asia & Australia", "reptile"),
    ("gecko", "Gecko", "warm regions worldwide", "reptile"),
    ("boa", "Boa", "South America", "reptile"),
    ("rattlesnake", "Crotalus", "the Americas", "reptile"),
    ("cobra", "Naja", "Africa & Asia", "reptile"),
    ("viper", "Vipera", "Eurasia", "reptile"),
    ("alligator", "Crocodilus lucius", "the American South", "reptile"),
    ("gharial", "Gavialis", "Indian rivers", "reptile"),
    ("toad", "Bufo", "worldwide", "amphibian"),
    ("tree frog", "Hyla", "the Americas & Eurasia", "amphibian"),
    ("axolotl", "Siredon", "Mexican lakes", "amphibian"),
    # ── more small things ─────────────────────────────────────────────────────
    ("bee", "Apis", "worldwide", "invert"),
    ("wasp", "Vespa", "the Northern Hemisphere", "invert"),
    ("ant", "Formica", "worldwide", "invert"),
    ("cicada", "Cicada", "warm regions", "invert"),
    ("locust", "Locusta", "Africa & Asia", "invert"),
    ("stag beetle", "Lucanus", "European forests", "invert"),
    ("scorpion", "Buthus", "warm regions worldwide", "invert"),
    ("spider", "Epeira", "worldwide", "invert"),
    ("centipede", "Scolopendra", "warm regions", "invert"),
    ("snail", "Helix", "worldwide", "invert"),
    ("hawk moth", "Sphinx", "worldwide", "invert"),
    ("silkworm", "Bombyx", "China", "invert"),
]

# Historical corpuses on Commons. `query` is a Cirrus search template
# ({latin}/{common}); `artist`/`place`/`years` back-fill the caption when the
# file's own metadata is silent; `kinds` (None = any) gates eligibility.
# `evidence` (case-insensitive regex) must match the file's title,
# description, categories, artist or credit: the search is full-text, so
# "John Gould quail" happily returns a light aircraft called the Quail and a
# 2023 photo of a live dove. `new_world` corpora drew only American fauna, so
# an Old World animal found there is a namesake (Catesby's "large Lark" is
# the meadowlark; Audubon's "Vulgo Pheasant" is the ruffed grouse).
COLLECTIONS = [
    {"key": "iz", "query": 'Iconographia Zoologica {latin}',
     "artist": None, "place": "Amsterdam", "years": "1700-1880", "kinds": None,
     "evidence": r"Iconographia Zoologica|UBA01|University of Amsterdam"},
    {"key": "gessner", "query": 'Gessner "Historiae animalium" {latin}',
     "artist": "Conrad Gessner", "place": "Zürich", "years": "1551-1558",
     "kinds": None, "evidence": r"Gess?ner|Historiae? animalium"},
    {"key": "buffon", "query": 'Buffon "Histoire naturelle" {latin}',
     "artist": "Buffon's engravers", "place": "Paris", "years": "1749-1788",
     "kinds": None, "evidence": r"Buffon|Histoire naturelle"},
    {"key": "brehm", "query": '"Brehms Tierleben" {latin}',
     "artist": "Alfred Brehm", "place": "Leipzig", "years": "1863-1869",
     "kinds": None, "evidence": r"Brehm"},
    {"key": "catesby", "query": 'Catesby "Natural History of Carolina" {common}',
     "artist": "Mark Catesby", "place": "England", "years": "1731-1743",
     "kinds": {"bird", "reptile", "fish", "invert"},
     "evidence": r"Catesby|natural history of Carolina", "new_world": True},
    {"key": "audubon", "query": 'Audubon "Birds of America" {common}',
     "artist": "John James Audubon", "place": "America", "years": "1827-1838",
     "kinds": {"bird"}, "evidence": r"Audubon|Birds of America",
     "new_world": True},
    {"key": "gould", "query": 'John Gould {common}',
     "artist": "John Gould", "place": "London", "years": "1840-1881",
     "kinds": {"bird"},
     # Not a bare "Gould": Jay Gould the financier is on Commons too.
     "evidence": r"John Gould|Elizabeth Gould|J\.? (?:and|&) E\.? Gould|"
                 r"\(Gould\)|Gould(?:Birds|'s)|H\. ?C\. Richter"},
]

# A native range rules out a New World corpus when it names only Old World
# places. Anything wide or vague ("worldwide", "the Northern Hemisphere",
# "coastal seas") keeps it in — the other filters still apply.
_OLD_WORLD = re.compile(
    r"Eurasia|Europe|Africa|Asia|Arabia|India|China|Australia|New Guinea|"
    r"New Zealand|Madagascar|Mauritius|Borneo|Sumatra|Mediterranean|"
    r"Indo-Pacific|Southern Ocean|Antarctica|steppes")
_NEW_WORLD_OR_WIDE = re.compile(
    r"(?i)America|Caribbean|Amazon|Andes|Mexic|Atlantic|Sargasso|worldwide|"
    r"Hemisphere|every continent|ocean|seas\b|coast|tropical|warm|northern|"
    r"wetlands|rivers|reefs|cliffs|moors")


def _could_be_new_world(native: str) -> bool:
    return not _OLD_WORLD.search(native) or bool(_NEW_WORLD_OR_WIDE.search(native))


# Titles that name an animal and depict another, where no general rule can
# tell (a period genus that leads the title looks exactly like a namesake's:
# "Phascolomys wombat" is the wombat, "Squilla mantis" the mantis shrimp).
# Common name -> regex over the title. Add to it when a veto finds one.
NAMESAKES = {
    "mantis": r"\bSquilla\b",
    "lion": r"(?i)chien[- ]lion|lion[- ]dog",
    # Catesby's turkey vulture: "Buteo species Gallinae Pavonis".
    "buzzard": r"(?i)turkey buzzard|Gallinae Pavonis",
    # Audubon's "Columbia Magpie or Jay" (Pica bullockii) is the Mexican
    # black-throated magpie-jay; his own Latin says Pica, so only a list helps.
    "magpie": r"(?i)magpie[- ]jay|magpie or jay",
}

ANIMAL_IMG = "animal.jpg"


_UNKNOWN_ARTIST = re.compile(
    r"^(unknown|unknown author|anonymous|anon|not stated|unspecified|\?)$", re.I)


def _clean_artist(s: str) -> str:
    """Normalise a Commons Artist value, or return "" if it names nobody.

    Two real-world shapes this handles: the field often repeats itself once
    (nested markup collapses to "Unknown authorUnknown author"), and a large
    share of plates are credited to "Unknown author" — which should read as
    no artist at all, so the caption falls back to the collection's.
    """
    words = s.split()
    half = len(words) // 2
    if words and len(words) % 2 == 0 and words[:half] == words[half:]:
        words = words[:half]
    s = " ".join(words)
    return "" if _UNKNOWN_ARTIST.match(s) else s


# A file is downloaded before anything can look at it, and some are nearly
# empty: a blank scan, a faint pencil sketch on a mount card. Ink coverage of
# the subject box (as the renderer finds it) separates them cleanly — those
# measured 0.2-3.3%, the faintest real plate 20%.
FAINT_INK = 0.05
FAINT_RETRIES = 3   # downloads per collection before falling through


def _too_faint(img: bytes) -> bool:
    """True when an image carries next to no ink, or isn't an image at all."""
    import io

    from PIL import Image, UnidentifiedImageError

    # Lazy: screens imports this module, and owns the ink analysis.
    import screens
    try:
        art = Image.open(io.BytesIO(img)).convert("RGB")
    except (UnidentifiedImageError, OSError) as e:
        log.warning("downloaded plate is not a readable image: %s", e)
        return True
    sheet, box, _ = screens._prep_plate(art)
    mask, (w, h) = screens._ink_mask(sheet.crop(box))
    return sum(1 for v in mask.getdata() if v) / (w * h) < FAINT_INK


def _try_collection(coll: dict, common: str, latin: str, slot: int,
                    vetoed=frozenset(), img_path: Path | None = None) -> dict | None:
    """One collection attempt: search, filter, deterministic pick, download.
    `vetoed` holds Commons file titles banned from the pane. The image is
    saved to `img_path` (default: the panel's own, ANIMAL_IMG).
    Returns the animal data dict (sans native/common) or None if unusable."""
    import re

    query = coll["query"].format(latin=latin, common=common) + " filetype:bitmap"
    raw = _get_json(
        "https://commons.wikimedia.org/w/api.php",
        params={
            "action": "query", "format": "json",
            "generator": "search", "gsrsearch": query,
            "gsrlimit": 25, "gsrnamespace": 6,
            "prop": "imageinfo", "iiprop": "url|extmetadata",
            "iiurlwidth": config.ANIMAL_IMG_WIDTH,
        },
    )
    pages = list(raw.get("query", {}).get("pages", {}).values())

    def _meta(p, key):
        v = p["imageinfo"][0].get("extmetadata", {}).get(key, {}).get("value", "")
        # Tags become spaces, not nothing: Commons nests these in markup, and
        # stripping to nothing glues words together ("authorUnknown").
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", str(v))).strip()

    def _is_modern_repro(p) -> bool:
        """True for a modern *photograph of* one of these plates (someone's
        shot of a library book) rather than a scan of the plate itself. Every
        corpus here predates 1900, so a present-day DateTimeOriginal gives it
        away. Such files are usable — but Commons credits the photographer,
        so their Artist/date must never reach the caption: the credit belongs
        to whoever drew the thing."""
        years = [int(y) for y in re.findall(r"\b(1[5-9]\d\d|20\d\d)\b",
                                            _meta(p, "DateTimeOriginal"))]
        return bool(years) and max(years) >= 1900
    # Drop anatomical dissection plates (Dutch/French/English tags — a pile of
    # sloth stomachs is not wall art; IZ files a hippo's jaw as "kaak" and a
    # hornbill's beak as "snavel") and whole-book Internet Archive dumps.
    anatomical = ("ingewanden", "anatomie", "skelet", "schedel", "gebit",
                  "spieren", "embryo", "ontleed", "anatomy", "skeleton",
                  "squelette", "glandes", "organes", "crane", "crâne",
                  "skull", "kaak", "snavel", "tanden", "hoorns", "baarmoeder",
                  "geslachtsorganen", "maag", "darmen", "hersenen")
    def _about(p) -> str:
        """What the file says about itself beyond its title."""
        return " ".join(_meta(p, k) for k in
                        ("ImageDescription", "Categories", "Artist", "Credit"))

    def _taxa(p) -> list[str]:
        """Taxa Commons files the picture under ("Cathartes aura
        (illustrations)"), which name the animal as it is known today."""
        cats = p["imageinfo"][0].get("extmetadata", {}).get(
            "Categories", {}).get("value", "")
        return [c.removesuffix(" (illustrations)").strip()
                for c in str(cats).split("|") if c.endswith(" (illustrations)")]

    # The title *and* the file's own description and categories: a skull on a
    # plinth is titled "Hyrax Buffon 1789" and only its description says so.
    pages = [p for p in pages if p.get("imageinfo")
             and "(IA " not in p.get("title", "")
             and not any(t in (p.get("title", "") + " " + _about(p)).lower()
                         for t in anatomical)]
    # The file must belong to the corpus the search was aimed at.
    if coll.get("evidence"):
        ev = re.compile(coll["evidence"], re.I)
        pages = [p for p in pages if ev.search(p.get("title", "") + " " + _about(p))]
    # Require the beast's name in the file TITLE, not just the search match —
    # full-text search happily returns a page of sea monsters whose prose
    # merely mentions rhinos. A collection with no titled plate is skipped;
    # the IZ backstop titles by binomial, so nearly every animal resolves.
    # A two-word Latin term must match in full: genus alone is ambiguous
    # ("Canis" would happily label a jackal as the wolf). A one-word term
    # must stand as the *genus*: leading the file name, or capitalised and
    # followed by a lowercase epithet — never a substring, or "Papilio" (the
    # butterflies) catches the fish Pteraclis papilio. The common name must
    # be a whole word, or "butterfly" catches butterflyfish.
    latin_l = latin.lower()

    # A plate found by its common name alone is checked against the taxa
    # Commons files it under: "The Turkey Buzzard" names a turkey and is
    # filed under Cathartes aura. A Latin match is not — the period genus
    # often differs from today's (our colugo is Galeopithecus, Commons'
    # Galeopterus), so its taxa would reject the right beast.
    genus_l = latin.split()[0].lower()

    def names_beast(p) -> bool:
        t = p.get("title", "").removeprefix("File:")
        if " " in latin:
            if latin_l in t.lower():
                return True
        elif (re.match(rf"{re.escape(latin)}\b", t, re.I)
              or re.search(rf"\b{re.escape(latin)} [a-z]", t)):
            return True
        if re.search(rf"(?i)\b{re.escape(common)}\b", t) is None:
            return False
        if common in NAMESAKES and re.search(NAMESAKES[common], t):
            return False
        taxa = _taxa(p)
        return not taxa or any(x.split()[0].lower() == genus_l for x in taxa)

    pages = [p for p in pages if p["title"] not in vetoed]
    pool = [p for p in pages if names_beast(p)]
    if not pool:
        return None
    # NYPL's "Birds of America" files are photos of the open book: spine,
    # page edges, a grey bed and a Kodak colour bar, which the subject crop
    # locks onto instead of the bird. Ranked like a modern photo.
    def _is_book_shot(p) -> bool:
        return "(NYPL " in p.get("title", "") or _meta(p, "Artist").startswith("Scan by")

    # Prefer a scan of the plate itself; fall back to a photograph of one.
    pool.sort(key=lambda p: p["title"])
    originals = [p for p in pool if not _is_modern_repro(p) and not _is_book_shot(p)]
    pool = originals or pool
    # The slot's pick, or the next ones in the pool if it turns out blank.
    for k in range(min(FAINT_RETRIES, len(pool))):
        pick = pool[(slot + k) % len(pool)]
        img = _get_bytes(pick["imageinfo"][0]["thumburl"])
        if not _too_faint(img):
            break
        log.info("skipped faint or blank plate %s", pick["title"])
    else:
        return None
    img_path = img_path or _cache_dir() / ANIMAL_IMG
    tmp = img_path.with_name(img_path.name + ".tmp")
    tmp.write_bytes(img)
    os.replace(tmp, img_path)

    title = pick["title"].removeprefix("File:")
    title = re.sub(r"\.(tiff?|jpe?g|png)$", "", title, flags=re.I)
    # Binomial: the genus word plus its species epithet, wherever it appears —
    # but an English word trailing the genus ("Rhinoceros woodcut") is not one.
    not_epithets = {"woodcut", "print", "plate", "engraving", "lithograph",
                    "illustration", "drawing", "painting", "by", "from", "in",
                    "and", "with", "adult", "male", "female", "young",
                    # corpus authors show up lowercased in some filenames
                    "brehm", "brehms", "gould", "audubon", "catesby",
                    "gessner", "gesner", "buffon", "seba"}
    genus_proper = latin.split()[0].capitalize()
    m = re.search(rf"(?i)\b{re.escape(latin.split()[0])}(?:\s+([a-z][a-z-]+))?", title)
    sci_name = latin
    if m:
        epithet = m.group(1)
        sci_name = (f"{genus_proper} {epithet.lower()}"
                    if epithet and epithet.lower() not in not_epithets
                    else genus_proper)
    # Year: any 15xx-19xx (or range) in the title, else the collection's era.
    # Credit and date always describe the original work, never the
    # photographer or the day they pressed the shutter.
    repro = _is_modern_repro(pick)
    ym = re.search(r"\b(1[5-9]\d\d(?:-1[5-9]\d\d)?)\b", title)
    if ym:
        year = ym.group(1)
    else:
        dy = [] if repro else re.findall(r"\b1[5-9]\d\d\b", _meta(pick, "DateTimeOriginal"))
        year = dy[0] if dy else coll["years"]
    raw_artist = "" if repro else _meta(pick, "Artist")
    # "Scan by NYPL" names the scanner, not the artist: treat it as absent,
    # so the corpus's own artist is credited.
    if re.match(r"(?i)(scan(ned)?|digiti[sz]ed|photographed) by\b", raw_artist):
        raw_artist = ""
    cleaned = _clean_artist(raw_artist)
    if raw_artist and not cleaned:
        # The file positively states the artist is unknown. Say nothing —
        # better a shorter caption than a confident guess, and far better
        # than printing the words "Unknown author" on the wall.
        artist = None
    elif 0 < len(cleaned) <= 40:
        artist = cleaned
    else:
        artist = coll["artist"]   # no Artist field at all: the corpus's own
    return {
        "path": str(img_path),
        "file": pick["title"],  # identity for the pane's image veto
        "sci_name": sci_name,
        "year": year,
        "artist": artist,
        "place": coll["place"],
        "collection": coll["key"],
    }


def cached_animal() -> dict | None:
    """The engraving currently cached (i.e. the one on the panel), without
    fetching — cheap enough for the pane's 10 s state poll."""
    meta = _cache_read("animal.json")
    return meta.get("data") if meta else None


def _resolve(slot: int, vetoed, img_path: Path) -> dict | None:
    """The animal for a content slot, tried across its eligible collections in rotation until one has a usable plate."""
    common, latin, native, kind = ANIMALS[slot % len(ANIMALS)]
    eligible = [c for c in COLLECTIONS
                if (c["kinds"] is None or kind in c["kinds"])
                and (not c.get("new_world") or _could_be_new_world(native))]
    rot = slot % len(eligible) if eligible else 0
    for coll in eligible[rot:] + eligible[:rot]:
        try:
            data = _try_collection(coll, common, latin, slot, vetoed, img_path)
        except Exception as e:
            log.warning("animal fetch via %s failed: %s", coll["key"], e)
            data = None
        if data:
            data.update({"common_name": common, "native": native, "slot": slot})
            return data
    return None


def get_animal(day: date | None = None, offset: int = 0,
               period_days: int = 1, vetoed=(), keep=()) -> dict | None:
    """The current engraving, as a data dict for the caption: common/sci name,
    year, artist + artist's place (collection defaults when the file is
    silent), the animal's native range.

    Deterministic per content slot; one fetch per slot; the collection rotates
    and falls through until one has a titled plate; falls back to the last
    successful image on total failure. `period_days` sets how often the animal
    changes (1 = daily); `offset` advances the sequence — the pane's "next
    animal" button. `vetoed` holds Commons file titles: a vetoed image is
    never picked again, and the same animal is drawn from its next plate.
    `keep` holds Commons file titles the user has reviewed or adjusted.
    """
    day = day or date.today()
    slot = slot_for(day, period_days, offset)
    vetoed = set(vetoed)
    meta = _cache_read("animal.json")
    # A cached entry without "file" predates image vetoes: refetch it once so
    # the pane can veto what's showing.
    if (meta and meta.get("data", {}).get("slot") == slot
            and meta["data"].get("file")
            and meta["data"]["file"] not in vetoed
            and (_cache_dir() / ANIMAL_IMG).exists()):
        return meta["data"]

    data = _take_upcoming(slot, vetoed, set(keep)) or _resolve(slot, vetoed, _cache_dir() / ANIMAL_IMG)
    if data:
        data["for_date"] = day.isoformat()
        _cache_write("animal.json", {"fetched_at": time.time(), "data": data})
        # The only record of what hung on the wall on a given day.
        log.info("animal for %s: %s via %s: %s", day.isoformat(), data["common_name"],
                 data["collection"], data["file"])
        return data

    common = ANIMALS[slot % len(ANIMALS)][0]
    _log_event(f"animal illustration fetch failed for {common} in all collections")
    if (meta and (_cache_dir() / ANIMAL_IMG).exists()
            and meta["data"].get("file") not in vetoed):
        log.warning("animal illustration fetch failed for %s in all collections, "
                    "keeping the previous one", common)
        return meta["data"]  # yesterday's beast beats no beast (unless vetoed)
    log.error("animal illustration fetch failed for %s in all collections, "
              "no illustration to show", common)
    return None


# ── upcoming animals (the review page) ───────────────────────────────────────
# Upcoming slots are resolved ahead of time into cache/upcoming/<slot>.json +
# <slot>.jpg, beside — never over — the panel's own animal.json/animal.jpg.
UPCOMING_RETRY_S = 6 * 3600
_upcoming_lock = threading.Lock()


def _upcoming_dir() -> Path:
    d = _cache_dir() / "upcoming"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _stored_upcoming(slot: int, vetoed) -> dict | None:
    """The stored upcoming animal for a slot, if it is still usable."""
    meta = _cache_read(f"upcoming/{slot}.json")
    d = meta.get("data") if meta else None
    if d and d.get("file") not in vetoed and Path(d.get("path", "")).exists():
        return d
    return None


def _gave_up_recently(slot: int) -> bool:
    meta = _cache_read(f"upcoming/{slot}.json")
    return bool(meta and meta.get("data") is None
                and time.time() - meta.get("fetched_at", 0) < UPCOMING_RETRY_S)


def _take_upcoming(slot: int, vetoed, keep) -> dict | None:
    """Copied into the panel's cache; None unless its file is in `keep` and the slot still maps to that animal."""
    d = _stored_upcoming(slot, vetoed)
    if (not d or d.get("file") not in keep
            or d.get("common_name") != ANIMALS[slot % len(ANIMALS)][0]):
        return None
    dest = _cache_dir() / ANIMAL_IMG
    tmp = dest.with_name(dest.name + ".tmp")
    try:
        tmp.write_bytes(Path(d["path"]).read_bytes())
        os.replace(tmp, dest)
    except OSError as e:
        log.warning("could not take the upcoming animal for slot %d, "
                    "fetching afresh: %s", slot, e)
        return None
    return {**d, "path": str(dest)}


def _fetch_upcoming(slot: int, vetoed) -> dict | None:
    """The slot's upcoming animal, resolved and stored on first sight; a slot
    that found nothing is retried only after UPCOMING_RETRY_S, so a dead
    upstream isn't hammered by the review page."""
    d = _stored_upcoming(slot, vetoed)
    if d or _gave_up_recently(slot):
        return d
    d = _resolve(slot, vetoed, _upcoming_dir() / f"{slot}.jpg")
    _cache_write(f"upcoming/{slot}.json", {"fetched_at": time.time(), "data": d})
    if d is None:
        log.warning("no upcoming animal found for slot %d (%s) in any collection",
                    slot, ANIMALS[slot % len(ANIMALS)][0])
    return d


def _upcoming_slots(start: date, days: int, offset: int, period_days: int) -> dict[int, list[str]]:
    slots: dict[int, list[str]] = {}
    for i in range(max(0, days)):
        d = start + timedelta(days=i)
        slots.setdefault(slot_for(d, period_days, offset), []).append(d.isoformat())
    return slots


def _on_panel(current: dict | None, slot: int, vetoed) -> bool:
    return bool(current and current.get("slot") == slot and current.get("file")
                and current["file"] not in vetoed
                and (_cache_dir() / ANIMAL_IMG).exists())


def upcoming_animals(start: date, days: int, offset: int = 0, period_days: int = 1,
                     vetoed=()) -> list[dict]:
    """The animals from `start` for `days` days, one {"slot", "dates", "animal",
    "pending"} per slot, read from the cache only (no lock, no network)."""
    vetoed = set(vetoed)
    current = cached_animal()
    out = []
    for slot, dates in _upcoming_slots(start, days, offset, period_days).items():
        pending = False
        if _on_panel(current, slot, vetoed):
            animal = current
        else:
            animal = _stored_upcoming(slot, vetoed)
            pending = animal is None and not _gave_up_recently(slot)
        out.append({"slot": slot, "dates": dates, "animal": animal, "pending": pending})
    return out


def fetch_upcoming(start: date, days: int, offset: int = 0, period_days: int = 1,
                   vetoed=()) -> None:
    """Resolve the missing slots one at a time (network-bound: call off the
    event loop) and prune passed slots."""
    vetoed = set(vetoed)
    slots = _upcoming_slots(start, days, offset, period_days)
    current = cached_animal()
    with _upcoming_lock:
        for slot in slots:
            if not _on_panel(current, slot, vetoed):
                _fetch_upcoming(slot, vetoed)
        if slots:
            _prune_upcoming(min(slots))


def _prune_upcoming(before: int) -> None:
    for p in _upcoming_dir().iterdir():
        try:
            slot = int(p.name.split(".")[0])
        except ValueError:
            continue
        if slot < before:
            try:
                p.unlink()
            except OSError as e:
                log.warning("could not prune upcoming file %s: %s", p.name, e)


def find_animal(file: str) -> dict | None:
    """An animal the panel shows now or the review page has upcoming, by Commons file title."""
    current = cached_animal()
    if current and current.get("file") == file and Path(current.get("path", "")).exists():
        return current
    for p in sorted(_upcoming_dir().glob("*.json")):
        d = _cache_read(f"upcoming/{p.name}")
        d = d.get("data") if d else None
        if d and d.get("file") == file and Path(d.get("path", "")).exists():
            return d
    return None


# ── daily photo (Immich, DECISIONS §32) ───────────────────────────────────────
# One photo a day from the household's Immich for the portrait daily screen
# (two in its two-photos mode, DECISIONS §39: a recent one and an older one,
# §40), chosen once per period of animal_period_days local days, as the animal
# is (the container's TZ, DECISIONS §11), and kept in DATA_DIR/cache/ so every
# render in the period shows the same one.

PHOTO_CACHE = "photo.json"
PHOTO_BATCH = 50     # assets per /search/random call
PHOTO_TRIES = 5      # previews tried before the pick counts as failed
_photo_lock = threading.Lock()
_photo_off_warned = False


def _immich_post(path: str, body: dict, timeout: float = 20.0):
    headers = {"User-Agent": _UA, "x-api-key": config.IMMICH_FRAME_API_KEY}
    with httpx.Client(timeout=timeout, headers=headers) as c:
        r = c.post(config.IMMICH_URL + path, json=body)
        r.raise_for_status()
        return r.json()


def _immich_bytes(path: str, params: dict | None = None, timeout: float = 30.0) -> bytes:
    headers = {"User-Agent": _UA, "x-api-key": config.IMMICH_FRAME_API_KEY}
    with httpx.Client(timeout=timeout, headers=headers) as c:
        r = c.get(config.IMMICH_URL + path, params=params)
        r.raise_for_status()
        return r.content


def _photo_dir() -> Path:
    d = _cache_dir() / "photo"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _months_before(day: date, months: int) -> date:
    """`day` moved back by whole calendar months, clamped to the month's end
    (31 May minus 3 months is 28 or 29 Feb)."""
    y, m0 = divmod(day.year * 12 + day.month - 1 - months, 12)
    first_next = date(y + (m0 == 11), (m0 + 1) % 12 + 1, 1)
    return date(y, m0 + 1, min(day.day, (first_next - timedelta(days=1)).day))


def _camera_photo(asset: dict) -> bool:
    """The junk filter: a photo from a camera (screenshots and saved images
    carry no camera make; a Screenshot_… file is one even if it does) that
    Immich has made a preview for. An asset still waiting for its thumbnail
    job has no thumbhash, and its preview 404s."""
    exif = asset.get("exifInfo") or {}
    name = str(asset.get("originalFileName") or "")
    return bool(exif.get("make")) and not name.startswith("Screenshot") \
        and bool(asset.get("thumbhash"))


def photo_place(city, state, country) -> str | None:
    """Where a photo was taken, as written on its polaroid: the city, then
    the state if there is one and it differs from the city, else the
    country. A missing part is dropped, never "Unknown"; None when there is
    nothing to say."""
    parts = [v.strip() if isinstance(v, str) else "" for v in (city, state, country)]
    city, state, country = parts
    second = state if state and state != city else country
    return ", ".join(p for p in dict.fromkeys((city, second)) if p) or None


def _taken(asset: dict) -> str | None:
    """The local date the photo was taken (Immich's localDateTime is the
    wall-clock time where it was taken, written with a Z), as an ISO date."""
    try:
        return date.fromisoformat(str(asset.get("localDateTime") or "")[:10]).isoformat()
    except ValueError:
        return None


def _photo_windows(day: date, slot: str) -> list[tuple[date | None, date | None]]:
    """The (taken after, taken before) windows a slot searches, in order,
    None for an open end (DECISIONS §40). "recent", the first photo: the
    last PHOTO_RECENT_DAYS, then the older window, then any date. "older",
    the second: PHOTO_OLDER_MONTHS ago, then anything before its newer end,
    then any date."""
    newer, older = (_months_before(day, m) for m in config.PHOTO_OLDER_MONTHS)
    old_window = (older, newer)
    if slot == "recent":
        return [(day - timedelta(days=config.PHOTO_RECENT_DAYS), None), old_window, (None, None)]
    if slot == "older":
        return [old_window, (None, newer), (None, None)]
    raise ValueError(f"unknown photo slot {slot!r}")


def _window_text(window: tuple[date | None, date | None]) -> str:
    after, before = window
    if after and before:
        return f"taken {after} to {before}"
    if after:
        return f"taken since {after}"
    return f"taken before {before}" if before else "taken any time"


def _pick_photo(day: date, slot: str, exclude: set[str] = frozenset()) -> dict:
    """Choose and download one photo for `day` in `slot` ("recent" or
    "older"), never an asset in `exclude`: a search per window of
    _photo_windows until one has a usable camera photo. Raises when none
    has, when every candidate's preview 404s, or when Immich fails."""
    from io import BytesIO
    from PIL import Image, ImageOps
    base = {"type": "IMAGE", "withExif": True, "size": PHOTO_BATCH}
    found: list[dict] = []
    windows = _photo_windows(day, slot)
    for i, window in enumerate(windows):
        after, before = window
        body = dict(base)
        if after:
            body["takenAfter"] = f"{after.isoformat()}T00:00:00.000Z"
        if before:
            body["takenBefore"] = f"{before.isoformat()}T00:00:00.000Z"
        found = list({a["id"]: a for a in _immich_post("/search/random", body)
                      if _camera_photo(a) and a.get("id") not in exclude}.values())
        if found:
            break
        if i + 1 < len(windows):
            log.info("no%s camera photos %s for the %s photo of %s; trying those %s",
                     " other" if exclude else "", _window_text(window), slot, day,
                     _window_text(windows[i + 1]))
    if not found:
        raise LookupError(f"no {'new ' if exclude else ''}photo in Immich: no"
                          f"{' other' if exclude else ''} camera photos with a preview")
    missing = []
    for asset in found[:PHOTO_TRIES]:
        try:
            raw = _immich_bytes(f"/assets/{asset['id']}/thumbnail", {"size": "preview"})
        except httpx.HTTPStatusError as e:
            if e.response.status_code != 404:
                raise
            missing.append(asset["id"])    # its preview isn't made yet: try the next
            continue
        # Immich's previews are already upright with the EXIF tag stripped
        # (checked against orientation 6 and 8 originals, 2026-11-23);
        # exif_transpose only acts if a tag is ever present.
        img = ImageOps.exif_transpose(Image.open(BytesIO(raw))).convert("RGB")
        name = f"{asset['id']}.jpg"
        tmp = _photo_dir() / f"{name}.tmp"
        img.save(tmp, "JPEG", quality=92)
        os.replace(tmp, _photo_dir() / name)
        exif = asset.get("exifInfo") or {}
        return {"id": asset["id"], "file": name, "for_date": day.isoformat(),
                "taken": _taken(asset),
                "place": photo_place(exif.get("city"), exif.get("state"), exif.get("country")),
                "city": exif.get("city"), "state": exif.get("state"),
                "country": exif.get("country"), "width": img.width, "height": img.height}
    raise LookupError(f"no preview for {len(missing)} candidate photos (404)")


def _with_path(pick: dict | None) -> dict | None:
    """The stored pick with its preview's path, or None if the preview is gone."""
    if not pick or not pick.get("file"):
        return None
    path = _photo_dir() / pick["file"]
    return {**pick, "path": str(path)} if path.exists() else None


def _prune_photos(keep: set[str]) -> None:
    """Keep the stored picks' previews and the newest others, up to PHOTO_KEEP
    in all."""
    others = sorted((p for p in _photo_dir().glob("*.jpg") if p.name not in keep),
                    key=lambda p: p.stat().st_mtime, reverse=True)
    for p in others[max(0, config.PHOTO_KEEP - len(keep)):]:
        try:
            p.unlink()
        except OSError as e:
            log.warning("could not prune photo preview %s: %s", p.name, e)


def _store_photos(first: dict | None, second: dict | None, tried: dict | None) -> None:
    """photo.json: {"pick": the first photo, "second": the second (two-photos
    mode, DECISIONS §39), "tried": the last failed attempt}. "pick" is the
    shape §32 stored, so an older file still loads and an older build can
    still read a newer one."""
    out = {k: v for k, v in (("pick", first), ("second", second), ("tried", tried)) if v}
    _cache_write(PHOTO_CACHE, out)
    _prune_photos({p["file"] for p in (first, second) if p})


def _shown(first: dict | None, second: dict | None, count: int) -> list[dict]:
    """The photos that hang: the first, and with count 2 the second unless
    it is the same asset."""
    out = [p for p in (first,) if p]
    if count == 2 and second and (not first or second["id"] != first["id"]):
        out.append(second)
    return out


def _photo_key_set() -> bool:
    global _photo_off_warned
    if config.IMMICH_FRAME_API_KEY:
        return True
    if not _photo_off_warned:
        log.warning("daily photo off: IMMICH_FRAME_API_KEY is not set")
        _photo_off_warned = True
    return False


def _same_period(for_date, day: date, period_days: int) -> bool:
    """True when a pick made for `for_date` (ISO) still holds on `day`: both
    fall in the same `period_days` bucket, the animal's (slot_for, without
    the animal's cycle offset)."""
    try:
        made = date.fromisoformat(str(for_date))
    except ValueError:
        return False
    return slot_for(made, period_days) == slot_for(day, period_days)


def get_photos(count: int = 1, day: date | None = None, period_days: int = 1) -> list[dict]:
    """The day's photos, `count` (1 or 2) at most: each {id, path, for_date,
    taken (ISO date or None), place (photo_place, or None), city, state,
    country, width, height}. The first is a recent photo, the second an
    older one (_photo_windows, DECISIONS §40). Chosen once per period, as
    the animal is (`period_days`, config animal_period_days; 1: once per
    local day); a later render in the period reuses them without asking
    Immich, and a missing photo asked for later in the period is added to
    the other (never the same asset), which stays.
    If choosing fails, the last good picks are kept (even an earlier day's)
    and the next try waits PHOTO_RETRY_S, so a failure is logged once per
    attempt rather than per render; too few usable photos counts as a
    failure for the missing one. Never raises: the render goes on without."""
    if not _photo_key_set():
        return []
    day = day or date.today()
    today = day.isoformat()
    with _photo_lock:
        cached = _cache_read(PHOTO_CACHE) or {}
        first, second = _with_path(cached.get("pick")), _with_path(cached.get("second"))
        have_first = bool(first and _same_period(first.get("for_date"), day, period_days))
        have_second = bool(second and _same_period(second.get("for_date"), day, period_days)
                           and not (have_first and second["id"] == first["id"]))
        if have_first and (count == 1 or have_second):
            return _shown(first, second, count)
        tried = cached.get("tried") or {}
        if tried.get("for") == today and time.time() - tried.get("at", 0) < config.PHOTO_RETRY_S:
            return _shown(first, second, count)
        picked: list[dict] = []
        tried = None
        try:
            if not have_first:
                first = _pick_photo(day, "recent", {second["id"]} if have_second else set())
                picked.append(first)
                if count == 2 and not have_second:
                    second = None    # an earlier period's second is not this one's
            if count == 2 and not have_second:
                second = _pick_photo(day, "older", {first["id"]})
                picked.append(second)
        except Exception as e:
            # Deliberately broad: whatever went wrong (Immich down, a bad
            # response, a full disk), the panel keeps the last photos.
            # Reported here, once per attempt.
            if picked:
                # Today's first is new; only the second failed: it hangs alone.
                log.warning("daily second photo pick for %s failed (the first hangs alone): %s: %s",
                            day, type(e).__name__, e)
                _log_event(f"daily second photo pick failed (the first hangs alone): "
                           f"{type(e).__name__}: {e}")
                tried = {"for": today, "at": time.time()}
            else:
                kept = _shown(first, second, count)
                what = ("keeping the photo" + "s" * (len(kept) > 1) + " from "
                        + ", ".join(dict.fromkeys(p["for_date"] for p in kept))) if kept else "no photo to show"
                slot = "second photo" if have_first else "photo"
                log.warning("daily %s pick for %s failed (%s): %s: %s",
                            slot, day, what, type(e).__name__, e)
                _log_event(f"daily {slot} pick failed ({what}): {type(e).__name__}: {e}")
                _store_photos(cached.get("pick"), cached.get("second"), {"for": today, "at": time.time()})
                return kept
        _store_photos(_bare(first), _bare(second), tried)
        for p in picked:
            log.info("photo for %s: asset %s", day, p["id"])
        return _shown(_with_path(first), _with_path(second), count)


def get_photo(day: date | None = None) -> dict | None:
    """The day's one photo (get_photos with count 1), or None."""
    photos = get_photos(1, day)
    return photos[0] if photos else None


def cycle_photos(count: int, day: date | None = None, slot: str | None = None) -> list[dict]:
    """The pane's "Next photo": choose a new photo for `slot` ("recent", the
    first, or "older", the second) and keep the other as it is; without a
    slot, choose `count` new photos (the recent one, and with count 2 the
    older one too, each from its own windows). Never one stored now, in
    either slot. The new picks are stored as the period's (so they hold and
    survive a restart). Raises on any failure, including too few new
    photos, and then the stored picks are left as they were."""
    if slot not in (None, "recent", "older"):
        raise ValueError(f"unknown photo slot {slot!r}")
    if not config.IMMICH_FRAME_API_KEY:
        raise LookupError("IMMICH_FRAME_API_KEY is not set")
    day = day or date.today()
    with _photo_lock:
        cached = _cache_read(PHOTO_CACHE) or {}
        old = [p for p in (cached.get("pick"), cached.get("second")) if p and p.get("id")]
        exclude = {p["id"] for p in old}
        if slot == "recent":
            picks = [_pick_photo(day, "recent", exclude)]
            first, second = picks[0], cached.get("second")
        elif slot == "older":
            picks = [_pick_photo(day, "older", exclude)]
            first, second = cached.get("pick"), picks[0]
        else:
            picks = [_pick_photo(day, "recent", exclude)]
            if count == 2:
                picks.append(_pick_photo(day, "older", exclude | {picks[0]["id"]}))
            # In one-photo mode the second is kept as it was: it shows again if
            # the pane switches to two photos in this period.
            first, second = picks[0], picks[1] if count == 2 else cached.get("second")
        _store_photos(first, second, None)
        for p in picks:
            log.info("photo for %s (cycled): asset %s", day, p["id"])
        return [_with_path(p) for p in picks]


def cached_photos() -> dict[str, dict | None]:
    """The stored picks by slot, {"recent": the first, "older": the
    second}, each with its preview's path or None, without asking Immich:
    for the pane's state poll. None for both while photos are off (no
    Immich key), as get_photos then hangs none."""
    if not config.IMMICH_FRAME_API_KEY:
        return {"recent": None, "older": None}
    cached = _cache_read(PHOTO_CACHE) or {}
    return {"recent": _with_path(cached.get("pick")), "older": _with_path(cached.get("second"))}


def _bare(pick: dict | None) -> dict | None:
    """A pick as stored: without its local path."""
    return {k: v for k, v in pick.items() if k != "path"} if pick else None
