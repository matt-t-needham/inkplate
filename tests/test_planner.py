"""The planner export → the planner screens (DECISIONS §31). Synthetic data."""

import json
import logging
import os
import time
from datetime import date, datetime, timedelta, timezone

import pytest

import config
import planner_source

GENERATED = datetime(2026, 11, 24, 4, 0, tzinfo=timezone.utc)   # 20:00 on the 23rd, LA


def _make_card(card_id: str, owner: str, n: int, name: str = "Goals",
               as_todos: bool = False) -> dict:
    """A size x size card, its first three squares done and its last empty."""
    return {"id": card_id, "owner": owner, "name": name, "size": n, "as_todos": as_todos,
            "squares": [{"row": i // n, "col": i % n,
                         "summary": f"Square {i}" if i < n * n - 1 else "",
                         "done": i < 3, "done_at": None} for i in range(n * n)]}


# People make cards: some have several, Together has none.
CARDS = [_make_card("c1", "kass", 3, "Garden"), _make_card("c2", "kass", 5, "Year list"),
         _make_card("c-3_x", "krista", 4, "Trips"), _make_card("c4", "matt", 4, "Skills"),
         _make_card("c5", "jeremy", 3, "Music", as_todos=True)]


def _next_square(card: str, text: str = "Square 3") -> dict:
    return {"kind": "square", "id": f"{card}:1:0", "card": card, "card_name": "Music",
            "text": text}


def _todo(text: str) -> dict:
    return {"kind": "todo", "id": text, "text": text}


def _export(**over) -> dict:
    return {"schema_version": 6, "generated_at": GENERATED.isoformat(), "cards": CARDS,
            "open": {"matt": [_todo("Sort the shed"), _todo("Oil the hinge")],
                     "kass": [],
                     "together": [_todo("Book a table")],
                     "jeremy": [_next_square("c5", "Learn three chords")], "krista": []},
            "completed": [], "calendar": None} | over


def _calendar(*events, fetched_at=GENERATED) -> dict:
    return {"fetched_at": fetched_at and fetched_at.isoformat(), "events": list(events)}


def _event(**over) -> dict:
    return {"date": "2026-11-24", "time": "18:30", "all_day": False, "owner": "together",
            "title": "Dinner"} | over


@pytest.fixture()
def export(tmp_path, monkeypatch):
    """Write an export where config points; returns the writer."""
    path = tmp_path / "inkplate.json"
    monkeypatch.setattr(config, "PLANNER_EXPORT", path)
    monkeypatch.setattr(planner_source, "_failures", 0)

    def write(**over):
        path.write_text(json.dumps(_export(**over)))
    return write


@pytest.fixture()
def los_angeles():
    # POSIX rule rather than a zone name: no tzdata needed in the image.
    old = os.environ.get("TZ")
    os.environ["TZ"] = "PST8PDT,M3.2.0,M11.1.0"
    time.tzset()
    yield
    if old is None:
        del os.environ["TZ"]
    else:
        os.environ["TZ"] = old
    time.tzset()


def test_export_maps_to_the_daily_screen_with_local_done_dates(export, los_angeles):
    """Each owner's open items with their rank in its list; a done_at after
    UTC midnight but before LA midnight is still the LA day before, and
    keeps its time to the second for ordering."""
    export(completed=[
        {"kind": "todo", "id": "t9", "owner": "together", "text": "Late one",
         "done_at": "2026-11-24T07:59:59.000000Z"},          # 23:59:59 on the 23rd, LA
        _square_done("c1", "kass") | {"done_at": "2026-11-24T08:00:00.000000Z"}])   # 00:00 on the 24th
    p = planner_source.get_planner(date(2026, 11, 23), now=GENERATED)
    assert p["todos"]["open"] == [{"owner": "m", "title": "Sort the shed", "rank": 0},
                                  {"owner": "m", "title": "Oil the hinge", "rank": 1},
                                  {"owner": "mk", "title": "Book a table", "rank": 0}]
    assert [(t["owner"], t["date"], datetime.fromisoformat(t["done_at"]))
            for t in p["todos"]["done"]] == [
        ("mk", "2026-11-23", datetime(2026, 11, 24, 7, 59, 59, tzinfo=timezone.utc)),
        ("k", "2026-11-24", datetime(2026, 11, 24, 8, tzinfo=timezone.utc))]
    assert (p["example"], p["example_events"], p["stale"]) == (False, True, None)


def test_jeremy_and_krista_are_never_on_the_daily_screen(export, monkeypatch):
    """Their cards' squares count as todos on the planner, open and done,
    but the daily screen shows M, K and MK only (DECISIONS §41), in either
    orientation, even when theirs are all there is."""
    import screens
    export(open={"matt": [], "kass": [], "together": [],
                 "jeremy": [_next_square("c5", "Learn three chords")],
                 "krista": [_next_square("c-3_x") | {"card_name": "Trips"}]},
           completed=[_square_done("c-3_x", "krista"), _square_done("c5", "jeremy")])
    tags = []
    real = screens._owner_tag

    def spy(d, x, y, w, h, owner, font, outline=3, faded=False):
        tags.append(owner)
        real(d, x, y, w, h, owner, font, outline, faded)
    monkeypatch.setattr(screens, "_owner_tag", spy)
    today = date(2026, 11, 23)
    planner = planner_source.get_planner(today, now=GENERATED)
    assert planner["example"] is False
    for size in ((1200, 1600), (1600, 1200)):
        tags.clear()
        screens._daily(*size, None, planner, today)
        assert not {"j", "kr"} & set(tags), size


def test_offline_marker_from_exactly_twice_the_cadence(export, los_angeles):
    export()
    limit = GENERATED + timedelta(seconds=config.PLANNER_STALE_S)
    today = date(2026, 11, 23)
    assert planner_source.get_planner(today, now=limit - timedelta(seconds=1))["stale"] is None
    # The export's own time, not the render's: the same text every render.
    for later in (limit, limit + timedelta(hours=1)):
        assert planner_source.get_planner(today, now=later)["stale"] == \
            "Planner offline since 20:00"


def test_no_calendar_feed_is_example_events_but_an_empty_week_is_real(export):
    """Null: the planner has no feeds, so the stub's events, labelled. An
    empty list: a real week with nothing in it, not example data."""
    today = date(2026, 11, 23)
    export()
    p = planner_source.get_planner(today, now=GENERATED)
    assert p["example_events"] is True and p["events"]
    export(calendar=_calendar())
    p = planner_source.get_planner(today, now=GENERATED)
    assert (p["events"], p["example_events"], p["stale"]) == ([], False, None)
    export(calendar=_calendar(_event(), _event(time=None, all_day=True, owner="kass")))
    p = planner_source.get_planner(today, now=GENERATED)
    assert [(e["owner"], e["time"], e["all_day"]) for e in p["events"]] == [
        ("mk", "18:30", False), ("k", None, True)]


@pytest.mark.parametrize("bad", [
    {"time": "24:00"}, {"time": "9:30"}, {"time": "18:30", "all_day": True},
    {"all_day": None}, {"date": "2026-02-30"}, {"date": "20261124"},
    {"owner": "jeremy"}, {"title": "  "}])
def test_a_malformed_event_makes_the_export_unusable(export, bad):
    export(calendar=_calendar(_event(), _event(**bad)))
    assert planner_source.get_planner(date(2026, 11, 23), now=GENERATED)["example"] is True


def test_calendar_offline_from_its_oldest_fetch_or_never(export, los_angeles):
    """Stale from CALENDAR_STALE_S after the last fetch, by the fetch's own
    time; a feed that never fetched is offline with no time."""
    today = date(2026, 11, 23)
    limit = GENERATED   # the export itself is fresh throughout
    export(calendar=_calendar(fetched_at=limit - timedelta(seconds=config.CALENDAR_STALE_S)))
    assert planner_source.get_planner(today, now=limit - timedelta(seconds=1))["stale"] is None
    assert planner_source.get_planner(today, now=limit)["stale"] == \
        "Calendar offline since 14:00"
    export(calendar=_calendar(fetched_at=None))
    assert planner_source.get_planner(today, now=GENERATED)["stale"] == "Calendar offline"


def test_a_stale_export_marker_wins_over_the_calendars(export, los_angeles):
    export(calendar=_calendar(fetched_at=None))
    later = GENERATED + timedelta(seconds=config.PLANNER_STALE_S)
    assert planner_source.get_planner(date(2026, 11, 23), now=later)["stale"] == \
        "Planner offline since 20:00"


def test_unusable_export_falls_back_to_the_labelled_stub_and_escalates(export, caplog):
    caplog.set_level(logging.WARNING, logger="inkplate.planner")
    today = date(2026, 11, 23)
    export(schema_version=5)
    levels = []
    for _ in range(3):
        p = planner_source.get_planner(today)
        assert p["example"] is True and p["stale"] is None
        levels.append(caplog.records[-1].levelname)
    assert levels == ["WARNING", "WARNING", "ERROR"]
    assert planner_source.get_bingo(today, "c4")["example"] is True


def test_the_panes_card_choice_is_the_card_drawn(data_dir, fake_data, export, monkeypatch):
    """The bingo screen draws the card chosen on the pane by id, and a new
    choice re-renders at the next wake, not the next slot, and tells the
    device to redraw."""
    import renderer
    import screens
    import state
    drawn = []
    real = screens._bingo
    monkeypatch.setattr(screens, "_bingo", lambda w, h, card: drawn.append(card) or real(w, h, card))
    export()
    state.update_config(screen="bingo", bingo_card="c1")
    m1 = renderer.ensure_fresh()
    assert renderer.ensure_fresh()["rendered_at"] == m1["rendered_at"]
    state.update_config(bingo_card="c2")
    m2 = renderer.ensure_fresh()
    assert (m1["bingo_card"], m2["bingo_card"]) == ("c1", "c2")
    assert m2["image_version"] == m1["image_version"] + 1
    assert [(c["example"], c["title"], c["owner"], c["size"], len(c["squares"]))
            for c in drawn] == [(False, "Garden", "k", 3, 9), (False, "Year list", "k", 5, 25)]


def test_a_missing_card_is_the_example_and_only_a_missing_choice_logs(export, caplog):
    caplog.set_level(logging.WARNING, logger="inkplate.planner")
    export()
    today = date(2026, 11, 23)
    card = planner_source.get_bingo(today, None)
    assert (card["example"], card["title"]) == (True, "Example card")
    assert not caplog.records
    card = planner_source.get_bingo(today, "gone")
    assert (card["example"], card["title"]) == (True, "Example card")
    assert "cards has no gone" in caplog.records[-1].getMessage()


def _square_done(card: str, owner: str) -> dict:
    return {"kind": "square", "id": f"{card}:0:0", "owner": owner, "card": card,
            "card_name": "Garden", "text": "Square 0", "row": 0, "col": 0,
            "done_at": "2026-11-24T01:00:00Z"}


@pytest.mark.parametrize("bad", ["count", "empty_done", "duplicate_id", "bad_id", "no_name",
                                 "no_as_todos", "square_unknown_card",
                                 "square_other_owners_card", "open_square_unknown_card",
                                 "open_todo_for_jeremy", "open_missing_owner", "open_eleven"])
def test_a_malformed_export_falls_back_to_the_stub(export, bad):
    """Any of these makes the whole export unusable, not just that card."""
    cards = [dict(c) for c in CARDS]
    over = {}
    if bad == "count":
        cards[1]["squares"] = _make_card("x", "kass", 4)["squares"]   # a 5x5 with 16
    elif bad == "empty_done":
        cards[1]["squares"] = [dict(sq) for sq in cards[1]["squares"]]
        cards[1]["squares"][-1]["done"] = True
    elif bad == "duplicate_id":
        cards[1]["id"] = "c1"
    elif bad == "bad_id":
        cards[1]["id"] = "c 2"
    elif bad == "no_name":
        cards[1]["name"] = "  "
    elif bad == "no_as_todos":
        del cards[1]["as_todos"]
    elif bad.startswith("open"):
        items = dict(_export()["open"])
        if bad == "open_square_unknown_card":
            items["jeremy"] = [_next_square("c9")]
        elif bad == "open_todo_for_jeremy":
            items["jeremy"] = [_todo("Not his")]
        elif bad == "open_eleven":
            items["matt"] = [_todo(f"t{i}") for i in range(planner_source.OPEN_MAX + 1)]
        else:
            del items["krista"]
        over["open"] = items
    elif bad == "square_unknown_card":
        over["completed"] = [_square_done("c9", "kass")]
    else:
        over["completed"] = [_square_done("c1", "matt")]
    export(cards=cards, **over)
    assert planner_source.get_bingo(date(2026, 11, 23), "c4")["example"] is True


def test_the_panes_card_list(export):
    """The pane lists every card; an unusable export lists none and says
    why, without counting towards the render's failure run."""
    export()
    cards, problem = planner_source.list_cards()
    assert problem is None
    assert cards[2] == {"id": "c-3_x", "owner": "krista", "name": "Trips", "size": 4}
    assert [c["id"] for c in cards] == ["c1", "c2", "c-3_x", "c4", "c5"]
    export(schema_version=3)
    cards, problem = planner_source.list_cards()
    assert cards == [] and "schema_version" in problem
    assert planner_source._failures == 0
