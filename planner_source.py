"""The planner service's export, read for the planner screens (DECISIONS §31).

The planner writes `inkplate.json` (schema_version 3) atomically, hourly and
on every edit; config.PLANNER_EXPORT names it. This module validates it and
hands the screens the shapes they draw:

- get_planner(today): the daily screen's {"events", "todos", ...} (the shape
  planner_stub.get_planner documents). Todos are real; events are still the
  stub's, because the export's calendar is empty until the calendar feed
  exists, so the page says "Example events".
- get_bingo(today, owner, size): the card the pane chose (3x3, 4x4 or 5x5;
  DECISIONS §33, §34). The export says nothing about what the panel shows.
"""

import json
import logging
from datetime import date, datetime, timedelta, timezone

import config
import planner_stub
from datasources import REPEATED_FAILURES

log = logging.getLogger("inkplate.planner")

SCHEMA_VERSION = 3
# The planner's owners → the screens' owner tags (DECISIONS §33).
OWNER_TAGS = {"matt": "m", "kass": "k", "together": "mk", "jeremy": "j", "krista": "kr"}
TODO_OWNERS = ("matt", "kass", "together")
SIZES = (3, 4, 5)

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


def _card(card) -> None:
    """One card: its id is "<owner>-<size>", and it has exactly one square
    per cell of its size x size grid. A square may be empty (summary ""),
    but an empty square can't be done."""
    if not isinstance(card, dict):
        raise ValueError("a card is not an object")
    owner = _owner(card.get("owner"), "a card's owner")
    n = card.get("size")
    if type(n) is not int or n not in SIZES:
        raise ValueError("a card's size is not 3, 4 or 5")
    if card.get("id") != f"{owner}-{n}":
        raise ValueError("a card's id is not its owner and size")
    _string(card.get("title"), "a card's title")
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


def _validate(data) -> dict:
    """The export if it matches schema_version 3, else ValueError naming the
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
    next_up = data.get("next_up")
    if not isinstance(next_up, dict):
        raise ValueError("next_up is not an object")
    for owner in TODO_OWNERS:
        item = next_up.get(owner)
        if item is not None:
            if not isinstance(item, dict):
                raise ValueError(f"next_up.{owner} is not an object")
            _string(item.get("text"), f"next_up.{owner}.text")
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


def _stale(data: dict, today: date, now: datetime | None) -> str | None:
    """The offline marker's text when the export is too old, else None. Its
    time is the export's own, so the text is the same every render."""
    now = now or datetime.now(timezone.utc)
    made = _timestamp(data["generated_at"], "generated_at")
    if now - made < timedelta(seconds=config.PLANNER_STALE_S):
        return None
    local = made.astimezone()   # the container's TZ, DECISIONS §11
    when = f"{local:%H:%M}" if local.date() == today else f"{local.day} {local:%b} {local:%H:%M}"
    return f"Planner offline since {when}"


def get_planner(today: date, now: datetime | None = None) -> dict:
    """The daily screen's data. `stale` is the offline marker's text or None;
    `example` means it is all the stub's, `example_events` that only the
    events are."""
    data = _load()
    stub = planner_stub.get_planner(today)
    if data is None:
        return {**stub, "stale": None}
    open_todos = [{"owner": OWNER_TAGS[o], "title": data["next_up"][o]["text"]}
                  for o in TODO_OWNERS if data["next_up"].get(o)]
    done_todos = [{"owner": OWNER_TAGS[t["owner"]], "title": t["text"],
                   "date": _timestamp(t["done_at"], "done_at").astimezone().date().isoformat()}
                  for t in data["completed"]]
    return {"events": stub["events"], "todos": {"open": open_todos, "done": done_todos},
            "example": False, "example_events": True, "stale": _stale(data, today, now)}


def card_id(owner: str, size: int) -> str:
    """The export's id for an owner's card of a size: "<owner>-<size>"."""
    return f"{owner}-{size}"


def get_bingo(today: date, owner: str, size: int, now: datetime | None = None) -> dict:
    """The bingo screen's card, the pane's choice of `owner` (a key of
    OWNER_TAGS) and `size` (SIZES): {title, owner (tag), size, squares: size
    x size {row, col, summary, done} in reading order, example, stale}.
    Without a usable export, or one without that card, the stub's example
    card in the chosen size and owner."""
    want = card_id(owner, size)
    data = _load(card=want)
    if data is None:
        return {**planner_stub.get_bingo(size), "owner": OWNER_TAGS[owner],
                "title": owner.capitalize(), "stale": None}
    card = next(c for c in data["cards"] if c["id"] == want)
    squares = sorted(({"row": s["row"], "col": s["col"], "summary": s["summary"],
                       "done": s["done"]} for s in card["squares"]),
                     key=lambda s: (s["row"], s["col"]))
    return {"title": card["title"], "owner": OWNER_TAGS[card["owner"]], "size": card["size"],
            "squares": squares, "example": False, "stale": _stale(data, today, now)}
