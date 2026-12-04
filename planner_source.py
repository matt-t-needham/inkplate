"""The planner service's export, read for the planner screens (DECISIONS §31).

The planner writes `inkplate.json` (schema_version 6) atomically, hourly and
on every edit; config.PLANNER_EXPORT names it. This module validates it and
hands the screens the shapes they draw:

- get_planner(today): the daily screen's {"events", "todos", ...} (the shape
  planner_stub.get_planner documents). Todos are real: M's, K's and MK's
  ranked open items, each a todo or a square of a card marked "as todos"
  (DECISIONS §36), and their completed ones; Jeremy's and Krista's are
  not on the daily screen (DECISIONS §41). Events are real too when the planner has calendar
  feeds (`calendar` an object, its events already per-day and local, an
  empty list a real empty week); with none (`calendar` null) they are the
  stub's and the page says "Example events". A calendar not fetched for
  CALENDAR_STALE_S gets the offline marker, unless the export's own wins
  (DECISIONS §37).
- get_bingo(today, card_id): the card the pane chose, by its id (DECISIONS
  §34, §35). The export says nothing about what the panel shows.
- list_cards(): the export's cards for the pane's picker.
"""

import json
import logging
import re
from datetime import date, datetime, timedelta, timezone

import config
import planner_stub
from datasources import REPEATED_FAILURES

log = logging.getLogger("inkplate.planner")

SCHEMA_VERSION = 6
# Calendar events are Matt's, Kass's or both (an event on both calendars).
CALENDAR_OWNERS = ("matt", "kass", "together")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
HHMM = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d")
# The planner's owners → the screens' owner tags (DECISIONS §33).
OWNER_TAGS = {"matt": "m", "kass": "k", "together": "mk", "jeremy": "j", "krista": "kr"}
# Only these own real todos; every owner can have a card's squares as todos
# (DECISIONS §36), so `open` has all five.
TODO_OWNERS = ("matt", "kass", "together")
# The owners the daily screen shows, open and done: Matt's choice, so the
# chain stays the household's (DECISIONS §41).
DAILY_OWNERS = ("matt", "kass", "together")
OPEN_MAX = 10   # an owner's open items in the export, at most
SIZES = (3, 4, 5)
# A card's id: opaque to the panel, made by the planner (DECISIONS §35).
CARD_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")

_failures = 0   # renders in a row that couldn't use the export


def _timestamp(v, what: str) -> datetime:
    """An ISO timestamp with an offset ("Z" or "+00:00"), as an aware datetime."""
    if not isinstance(v, str):
        raise ValueError(f"{what} is not a timestamp string")
    try:
        dt = datetime.fromisoformat(v)
    except ValueError:
        raise ValueError(f"{what} is not an ISO timestamp") from None
    if dt.tzinfo is None:
        raise ValueError(f"{what} has no UTC offset")
    return dt


def _string(v, what: str) -> str:
    if not isinstance(v, str):
        raise ValueError(f"{what} is not a string")
    return v


def _owner(v, what: str, owners=OWNER_TAGS) -> str:
    """A key of `owners`. Type-checked first: an unhashable value would
    raise TypeError on the membership test, escaping the fallback."""
    if not isinstance(v, str) or v not in owners:
        raise ValueError(f"{what} is not a known owner")
    return v


def is_card_id(v) -> bool:
    """Whether `v` has the shape of a card id (CARD_ID)."""
    return isinstance(v, str) and CARD_ID.fullmatch(v) is not None


def _card(card) -> None:
    """One card, made by a person on the planner: an opaque id, an owner, a
    non-empty name, a size and whether its squares count as todos, and
    exactly one square per cell of its size x size grid. A square may be empty (summary ""), but an empty square
    can't be done."""
    if not isinstance(card, dict):
        raise ValueError("a card is not an object")
    if not is_card_id(card.get("id")):
        raise ValueError("a card's id is not 1-64 letters, digits, _ or -")
    _owner(card.get("owner"), "a card's owner")
    if not _string(card.get("name"), "a card's name").strip():
        raise ValueError("a card's name is empty")
    n = card.get("size")
    if type(n) is not int or n not in SIZES:
        raise ValueError("a card's size is not 3, 4 or 5")
    if type(card.get("as_todos")) is not bool:
        raise ValueError("a card's as_todos is not true or false")
    squares = card.get("squares")
    if not isinstance(squares, list) or len(squares) != n * n:
        raise ValueError("a card does not have size x size squares")
    cells = set()
    for sq in squares:
        if not isinstance(sq, dict):
            raise ValueError("a square is not an object")
        r, c = sq.get("row"), sq.get("col")
        if type(r) is not int or type(c) is not int or not (0 <= r < n and 0 <= c < n):
            raise ValueError("a square is off its card's grid")
        summary = _string(sq.get("summary"), "a square's summary")
        if type(sq.get("done")) is not bool:
            raise ValueError("a square's done is not true or false")
        if sq["done"] and not summary.strip():
            raise ValueError("an empty square is done")
        cells.add((r, c))
    if len(cells) != n * n:
        raise ValueError("a card has two squares in one cell")


def _calendar(cal) -> None:
    """Null (no calendar feeds on the planner) or {fetched_at: a timestamp
    or null (a feed never fetched), events: [{date, time, all_day, owner,
    title}]}: an ISO date, "HH:MM" or null (always null all day), a
    calendar owner and a title that isn't blank."""
    if cal is None:
        return
    if not isinstance(cal, dict):
        raise ValueError("calendar is not null or an object")
    if "fetched_at" not in cal:
        raise ValueError("calendar has no fetched_at")
    if cal["fetched_at"] is not None:
        _timestamp(cal["fetched_at"], "calendar.fetched_at")
    events = cal.get("events")
    if not isinstance(events, list):
        raise ValueError("calendar.events is not a list")
    for ev in events:
        if not isinstance(ev, dict):
            raise ValueError("an event is not an object")
        day = ev.get("date")
        try:
            if not isinstance(day, str) or not DATE.fullmatch(day):
                raise ValueError
            date.fromisoformat(day)
        except ValueError:
            raise ValueError("an event's date is not YYYY-MM-DD") from None
        if "time" not in ev:
            raise ValueError("an event has no time")
        t = ev["time"]
        if t is not None and not (isinstance(t, str) and HHMM.fullmatch(t)):
            raise ValueError("an event's time is not HH:MM or null")
        if type(ev.get("all_day")) is not bool:
            raise ValueError("an event's all_day is not true or false")
        if ev["all_day"] and t is not None:
            raise ValueError("an all-day event has a time")
        _owner(ev.get("owner"), "an event's owner", CALENDAR_OWNERS)
        if not _string(ev.get("title"), "an event's title").strip():
            raise ValueError("an event's title is empty")


def _open_item(item, owner: str, card_owner: dict) -> None:
    """One of `owner`'s ranked open items: a todo (only TODO_OWNERS own
    those) or a square of one of `owner`'s cards, with its text."""
    what = f"open.{owner}"
    if not isinstance(item, dict):
        raise ValueError(f"an item of {what} is not an object")
    kind = item.get("kind")
    if kind == "todo":
        if owner not in TODO_OWNERS:
            raise ValueError(f"an item of {what} is a todo, but {owner} owns none")
    elif kind == "square":
        card = item.get("card")
        if not isinstance(card, str) or card_owner.get(card) != owner:
            raise ValueError(f"an item of {what} names a card that is not its owner's")
        _string(item.get("card_name"), f"an item of {what}'s card_name")
    else:
        raise ValueError(f"an item of {what}'s kind is not todo or square")
    _string(item.get("text"), f"an item of {what}'s text")


def _validate(data) -> dict:
    """The export if it matches schema_version 6, else ValueError naming the
    field (never its contents: todo text is personal). Every shape is
    checked before it is used, so any malformed export is a ValueError."""
    if not isinstance(data, dict):
        raise ValueError("export is not an object")
    v = data.get("schema_version")
    if type(v) is not int or v != SCHEMA_VERSION:
        raise ValueError(f"schema_version is not {SCHEMA_VERSION}")
    _timestamp(data.get("generated_at"), "generated_at")
    cards = data.get("cards")
    if not isinstance(cards, list):
        raise ValueError("cards is not a list")
    for card in cards:
        _card(card)
    card_owner = {c["id"]: c["owner"] for c in cards}
    if len(card_owner) != len(cards):
        raise ValueError("two cards share an id")
    items = data.get("open")
    if not isinstance(items, dict):
        raise ValueError("open is not an object")
    for owner in OWNER_TAGS:
        if owner not in items:
            raise ValueError(f"open has no {owner}")
        ranked = items[owner]
        if not isinstance(ranked, list) or len(ranked) > OPEN_MAX:
            raise ValueError(f"open.{owner} is not a list of at most {OPEN_MAX}")
        for item in ranked:
            _open_item(item, owner, card_owner)
    completed = data.get("completed")
    if not isinstance(completed, list):
        raise ValueError("completed is not a list")
    for item in completed:
        if not isinstance(item, dict):
            raise ValueError("a completed item is not an object")
        kind = item.get("kind")
        if kind == "todo":
            _owner(item.get("owner"), "a completed todo's owner", TODO_OWNERS)
        elif kind == "square":
            owner = _owner(item.get("owner"), "a completed square's owner")
            card = item.get("card")
            if not isinstance(card, str) or card_owner.get(card) != owner:
                raise ValueError("a completed square's card is not one of its owner's")
        else:
            raise ValueError("a completed item's kind is not todo or square")
        _string(item.get("text"), "a completed item's text")
        _timestamp(item.get("done_at"), "a completed item's done_at")
    if "calendar" not in data:
        raise ValueError("export has no calendar")
    _calendar(data["calendar"])
    return data


def _read():
    """The validated export, or raises OSError/ValueError (a bad file, bad
    UTF-8 and bad JSON are all one of those). None when no export is
    configured."""
    if config.PLANNER_EXPORT is None:
        return None
    return _validate(json.loads(config.PLANNER_EXPORT.read_text(encoding="utf-8")))


def _load(card: str | None = None) -> dict | None:
    """The export for a render, logging a failure (WARNING, ERROR from
    REPEATED_FAILURES in a row) and a recovery after a reported run. None:
    draw the example data. A render never fails because of the planner.
    Given a card id, an export without that card is a failure too."""
    global _failures
    try:
        data = _read()
        if data is not None and card is not None and \
                not any(c["id"] == card for c in data["cards"]):
            raise ValueError(f"cards has no {card}")
    except (OSError, ValueError) as e:
        _failures += 1
        level = logging.ERROR if _failures >= REPEATED_FAILURES else logging.WARNING
        run = f" ({_failures} in a row)" if _failures > 1 else ""
        log.log(level, "planner export unusable%s, drawing example data: %s: %s",
                run, e.__class__.__name__, e)
        return None
    if data is not None:
        if _failures >= REPEATED_FAILURES:
            log.info("planner export recovered after %d in a row", _failures)
        _failures = 0
    return data


def _since(t: datetime, today: date) -> str:
    """`t` in local time for an offline marker: HH:MM today, else with its
    day and month."""
    local = t.astimezone()   # the container's TZ, DECISIONS §11
    return f"{local:%H:%M}" if local.date() == today else f"{local.day} {local:%b} {local:%H:%M}"


def _stale(data: dict, today: date, now: datetime | None) -> str | None:
    """The offline marker's text when the export is too old, else None. Its
    time is the export's own, so the text is the same every render."""
    now = now or datetime.now(timezone.utc)
    made = _timestamp(data["generated_at"], "generated_at")
    if now - made < timedelta(seconds=config.PLANNER_STALE_S):
        return None
    return f"Planner offline since {_since(made, today)}"


def _calendar_stale(cal: dict, today: date, now: datetime | None) -> str | None:
    """The offline marker's text when the calendar's oldest feed was last
    fetched CALENDAR_STALE_S ago or more, or never, else None (DECISIONS
    §37)."""
    if cal["fetched_at"] is None:
        return "Calendar offline"
    now = now or datetime.now(timezone.utc)
    fetched = _timestamp(cal["fetched_at"], "calendar.fetched_at")
    if now - fetched < timedelta(seconds=config.CALENDAR_STALE_S):
        return None
    return f"Calendar offline since {_since(fetched, today)}"


def get_planner(today: date, now: datetime | None = None) -> dict:
    """The daily screen's data. `stale` is the offline marker's text or None
    (the export's own staleness before the calendar's: one marker);
    `example` means it is all the stub's, `example_events` that only the
    events are (the planner has no calendar feeds)."""
    data = _load()
    stub = planner_stub.get_planner(today)
    if data is None:
        return {**stub, "stale": None}
    # M's, K's and MK's open items with their rank in the owner's list (the
    # screen interleaves them by it); a square's row is its text alone,
    # without its card's name, to keep the row short. Done items carry
    # when, to the second, so the latest can come first, and their local
    # date to show.
    open_todos = [{"owner": OWNER_TAGS[o], "title": item["text"], "rank": rank}
                  for o in DAILY_OWNERS for rank, item in enumerate(data["open"][o])]
    done_todos = []
    for t in data["completed"]:
        if t["owner"] in DAILY_OWNERS:
            at = _timestamp(t["done_at"], "done_at")
            done_todos.append({"owner": OWNER_TAGS[t["owner"]], "title": t["text"],
                               "done_at": at.isoformat(),
                               "date": at.astimezone().date().isoformat()})
    cal = data["calendar"]
    if cal is None:
        events = stub["events"]
    else:
        events = [{"date": e["date"], "time": e["time"], "all_day": e["all_day"],
                   "owner": OWNER_TAGS[e["owner"]], "title": e["title"]}
                  for e in cal["events"]]
    stale = _stale(data, today, now)
    if stale is None and cal is not None:
        stale = _calendar_stale(cal, today, now)
    return {"events": events, "todos": {"open": open_todos, "done": done_todos},
            "example": False, "example_events": cal is None, "stale": stale}


def list_cards() -> tuple[list[dict], str | None]:
    """The export's cards for the pane's picker, [{id, owner, name, size}] in
    the export's order, and why there are none when the export is missing
    or unusable (else None). Not counted towards the render's failure run:
    the pane polls this, and the render logs the same failure itself."""
    try:
        data = _read()
    except (OSError, ValueError) as e:
        return [], f"planner export unusable: {e}"
    if data is None:
        return [], "no planner export configured"
    return [{k: c[k] for k in ("id", "owner", "name", "size")} for c in data["cards"]], None


def get_bingo(today: date, card_id: str | None, now: datetime | None = None) -> dict:
    """The bingo screen's card, the one the pane chose by id: {title (the
    card's name), owner (tag), size, squares: size x size {row, col,
    summary, done} in reading order, example, stale}. With no card chosen,
    without a usable export, or with one that lacks the chosen card, the
    stub's labelled example card; only the last two are logged."""
    data = _load(card=card_id)
    if data is None or card_id is None:
        return {**planner_stub.get_bingo(), "stale": None}
    card = next(c for c in data["cards"] if c["id"] == card_id)
    squares = sorted(({"row": s["row"], "col": s["col"], "summary": s["summary"],
                       "done": s["done"]} for s in card["squares"]),
                     key=lambda s: (s["row"], s["col"]))
    return {"title": card["name"], "owner": OWNER_TAGS[card["owner"]], "size": card["size"],
            "squares": squares, "example": False, "stale": _stale(data, today, now)}
